// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.net.URLEncoder
import org.junit.Assert.*
import org.junit.Test

class BrowserAuthTest {
    private val codex="https://auth.openai.com/oauth/authorize"
    private val siwc="https://auth.openai.com/api/accounts/authorize"
    private val claude="https://claude.com/cai/oauth/authorize"
    private val google="https://accounts.google.com/o/oauth2/v2/auth"
    private val github="https://github.com/login/oauth/authorize"
    private val callback="http://127.0.0.1:1455/auth/callback"
    private val challenge="abcdefghijklmnopqrstuvwxyz0123456789_A-BCDE"
    private fun link(endpoint:String=codex,target:String=callback)=
        endpoint+"?response_type=code&client_id=example_app&redirect_uri="+URLEncoder.encode(target,"UTF-8")+
            "&scope=openid+email%20profile&state=example_private_state&code_challenge=$challenge&code_challenge_method=S256"

    @Test fun preserveExactCodexAndOpenCodeRequestsIncludingDynamicPorts() {
        val first=link(codex,"http://localhost:1455/auth/callback")+
            "&codex_cli_simplified_flow=true&id_token_add_organizations=true&originator=codex_cli_rs"
        val registration=link(siwc,"http://127.0.0.1:50441/auth/callback")
            .replace("example_app","dynamic_agent_client")+
            "&agent_name_hint=OpenCode&resource=https%3A%2F%2Fapi.openai.com%2Fv1&nonce=test&ext_agent_host_id=urn%3Auuid%3Aexample"
        for((url,port) in listOf(first to 1455,registration to 50441,
            registration.replace("dynamic_agent_client","oaiapp_example") to 50441)) {
            val request=checkNotNull(BrowserAuth.parse(url))
            assertEquals(url,request.url)
            assertEquals("OpenAI",request.label)
            assertEquals("auth.openai.com",request.host)
            assertEquals("Local callback",request.flow)
            assertEquals(port,request.port)
            assertFalse(request.toString().contains("example_private_state"))
            assertFalse(request.toString().contains(challenge))
        }
        assertNull(BrowserAuth.parse(link(siwc,"http://localhost:1455/auth/callback")))
    }

    @Test fun providerSpecificPathsAndCodeFlags() {
        for(endpoint in listOf(claude,"https://claude.ai/oauth/authorize",
                "https://platform.claude.com/oauth/authorize","https://console.anthropic.com/oauth/authorize")) {
            val url=link(endpoint,"http://localhost:59111/callback")+"&code=true"
            assertEquals(59111,BrowserAuth.parse(url)?.port)
            assertNull(BrowserAuth.parse(url.replace("code=true","code=secret")))
            assertNull(BrowserAuth.parse(link(endpoint,callback)))
        }
        val manual="https://platform.claude.com/oauth/code/callback"
        val request=checkNotNull(BrowserAuth.parse(link(claude,manual)))
        assertEquals("Manual code",request.flow)
        assertNull(request.port)
        assertNull(BrowserAuth.parse(link(codex,manual)))
        assertNull(BrowserAuth.parse(link(claude,manual+"/extra")))
        assertEquals(1024,BrowserAuth.parse(link(google,"http://127.0.0.1:1024/")+"&access_type=offline")?.port)
        assertEquals(65535,BrowserAuth.parse(link("https://accounts.google.com/o/oauth2/auth",
            "http://localhost:65535/auth/callback")+"&prompt=consent")?.port)
        assertEquals(33000,BrowserAuth.parse(link(github,"http://[::1]:33000/callback")
            .replace("response_type=code&",""))?.port)
    }

    @Test fun devicePagesAreFixedWithoutPrepopulatedCodes() {
        for(url in listOf("https://auth.openai.com/codex/device","https://github.com/login/device")) {
            val request=checkNotNull(BrowserAuth.parse(url))
            assertEquals("Device code",request.flow)
            assertNull(request.port)
            for(suffix in listOf("/","?","?user_code=1234","#anything","%00","\n"))
                assertNull(BrowserAuth.parse(url+suffix))
        }
    }

    @Test fun rejectAmbiguousTargetsAndUnsupportedProviders() {
        for(prefix in listOf("http://auth.openai.com","https://auth.openai.com.example",
            "https://user@auth.openai.com","https://auth.openai.com@evil.example",
            "https://auth.openai.com:443","https://auth.openai.com.","intent://auth.openai.com",
            "https://auth%2eopenai.com","https://auth.openai.com\\evil.example"))
            assertNull(BrowserAuth.parse(link(prefix+"/oauth/authorize")))
        for(target in listOf("http://localhost.evil.example:1455/auth/callback",
            "http://127.0.0.1@evil.example:1455/auth/callback","http://user@localhost:1455/auth/callback",
            "http://0.0.0.0:1455/auth/callback","http://127.1:1455/auth/callback",
            "http://2130706433:1455/auth/callback",callback.replace("127.0.0.1","10.0.0.1"),
            callback.replace("1455","1023"),callback.replace("1455","65536"),callback.replace("1455","01455"),
            callback.replace(":1455",""),callback.replace("http:","https:"),
            callback+"/..",callback+"?next=example",callback+"#token",callback+"%00",
            "intent://example","https://evil.example","file:///tmp/example", "claude://callback"))
            assertNull(BrowserAuth.parse(link(codex,target)))
    }

    @Test fun freebuffOnlyAcceptsOneLocalLaunch() {
        val url="http://127.0.0.1:50731/auth/login/launch/$challenge"
        val request=checkNotNull(BrowserAuth.parse(url))
        assertEquals(url,request.url)
        assertEquals(50731,request.port)
        assertFalse(request.toString().contains(challenge))
        for(bad in listOf(url.replace("launch","confirm"),url.replace("50731","65536"),
            url.replace("127.0.0.1","localhost"),url+"?next=x",url+"a",url.dropLast(1)))
            assertNull(BrowserAuth.parse(bad))
    }

    @Test fun rejectSecretsDowngradesAndParameterSmuggling() {
        val url=link()
        for(suffix in listOf("&state=duplicate","&%73tate=duplicate","&redirect_uri=duplicate",
            "&Redirect_uri=duplicate","&code=true","&code_verifier=secret","&id_token_hint=secret",
            "&client_secret=secret","&access_token=secret","&refresh_token=secret","&next=another",
            "&resource=https%3A%2F%2Fevil.example","&scope=a","&prompt=ok%26code%3Dx","&prompt=%0a",
            "&prompt=%ff","&prompt=%","&prompt=%2500",";state=x","#fragment","&"," ",
            "&login_hint="+"a".repeat(8192))) assertNull(BrowserAuth.parse(url+suffix))
        for((field,bad) in listOf("state=" to "x=","client_id=example_app" to "client_id=",
            "response_type=code" to "response_type=token","code_challenge_method=S256" to "code_challenge_method=plain",
            challenge to "short","%3A" to "%253A","example_private_state" to "x"))
            assertNull(BrowserAuth.parse(url.replace(field,bad)))
    }
}
