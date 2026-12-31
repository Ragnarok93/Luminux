// SPDX-License-Identifier: GPL-3.0-or-later
package app.luminux.android

import java.net.URLDecoder

// Keep the original URL in memory only. It contains a live authorization
// request. Never put it in toString, diagnostics, extras or saved state.
// The requesting tool owns the listener, state check and PKCE exchange.
internal class BrowserAuth private constructor(
    val url:String,val label:String,val host:String,val port:Int?,val flow:String
):CutefishRequest {
    private enum class Provider(val label:String,val paths:Set<String>,val options:Set<String>) {
        OPENAI("OpenAI",setOf("/auth/callback"),setOf(
            "id_token_add_organizations","codex_cli_simplified_flow","originator",
            "allowed_workspace_id","current_workspace_id","connection","screen_hint",
            "agent_name_hint","ext_agent_host_id","resource")),
        CLAUDE("Claude",setOf("/callback"),setOf(
            "code","orgUUID","organization","login_method","screen_hint")),
        GOOGLE("Google",setOf("","/","/auth/callback","/callback","/oauth2callback"),setOf(
            "access_type","include_granted_scopes","approval_prompt","enable_granular_consent","hd","authuser")),
        GITHUB("GitHub",setOf("/callback","/auth/callback"),setOf("login","allow_signup"))
    }

    companion object {
        private const val SIWC="https://auth.openai.com/api/accounts/authorize"
        private val endpoints=mapOf(
            SIWC to Provider.OPENAI,
            "https://auth.openai.com/oauth/authorize" to Provider.OPENAI,
            "https://claude.com/cai/oauth/authorize" to Provider.CLAUDE,
            "https://claude.ai/oauth/authorize" to Provider.CLAUDE,
            "https://platform.claude.com/oauth/authorize" to Provider.CLAUDE,
            "https://console.anthropic.com/oauth/authorize" to Provider.CLAUDE,
            "https://accounts.google.com/o/oauth2/v2/auth" to Provider.GOOGLE,
            "https://accounts.google.com/o/oauth2/auth" to Provider.GOOGLE,
            "https://github.com/login/oauth/authorize" to Provider.GITHUB
        )
        private val common=setOf("response_type","client_id","redirect_uri","scope","state",
            "code_challenge","code_challenge_method","nonce","prompt","login_hint")
        private val client=Regex("""[A-Za-z0-9_.~-]{1,256}""")
        private val state=Regex("""[A-Za-z0-9_./~+:-]{8,512}={0,2}""")
        private val challenge=Regex("""[A-Za-z0-9_-]{43}""")
        private val freebuff=Regex("""http://127[.]0[.]0[.]1:([1-9][0-9]{3,4})/auth/login/launch/[A-Za-z0-9_-]{43}""")
        private val local=Regex("""http://(127[.]0[.]0[.]1|localhost|\[::1\]):([1-9][0-9]{3,4})(/.*)?""")

        fun parse(url:String):BrowserAuth? {
            if(url.length !in 1..8192 || url.any { it.code !in 33..126 || it in "#\\;\"<>|^{}" }) return null
            // These fixed landing pages take no device code, query or fragment.
            when(url) {
                "https://auth.openai.com/codex/device" ->
                    return BrowserAuth(url,"OpenAI","auth.openai.com",null,"Device code")
                "https://github.com/login/device" ->
                    return BrowserAuth(url,"GitHub","github.com",null,"Device code")
            }
            // Freebuff's one-time entry point is local. Never accept the
            // /confirm return URL or a remote URL containing an auth code.
            freebuff.matchEntire(url)?.let {
                val port=it.groupValues[1].toInt()
                if(port in 1024..65535) return BrowserAuth(url,"Freebuff","127.0.0.1",port,"Local launch")
            }
            // Match the complete raw prefix. No authority normalization, alternate
            // ports, encoded paths, suffix matching or embedded credentials.
            val endpoint=url.substringBefore('?')
            val provider=endpoints[endpoint] ?: return null
            val host=endpoint.removePrefix("https://").substringBefore('/')
            val params=mutableMapOf<String,String>()
            for(pair in url.substringAfter('?', "").split('&')) {
                val name=pair.substringBefore('=')
                if(name in params || (name !in common && name !in provider.options)) return null
                val raw=pair.substringAfter('=',"")
                val value=try { URLDecoder.decode(raw,"UTF-8") } catch(_:IllegalArgumentException) { return null }
                // Reject malformed UTF-8, double encoding, and second separators.
                // Never reserialize this map into the browser request.
                if(value.isBlank() || value.any { it.code !in 32..126 || it in "\\%#&;?" }) return null
                params[name]=value
            }
            if(!client.matches(params["client_id"].orEmpty()) || !state.matches(params["state"].orEmpty()) ||
                params["code_challenge_method"]!="S256" || !challenge.matches(params["code_challenge"].orEmpty()))
                return null
            if(params["response_type"]!="code" && !(provider==Provider.GITHUB && "response_type" !in params))
                return null
            // Claude Code uses a boolean flag called "code" in its request.
            if("code" in params && params["code"]!="true") return null
            if("resource" in params && params["resource"]!="https://api.openai.com/v1") return null
            val target=params["redirect_uri"] ?: return null
            if(provider==Provider.CLAUDE && (target=="https://platform.claude.com/oauth/code/callback" ||
                    target=="https://console.anthropic.com/oauth/code/callback"))
                return BrowserAuth(url,provider.label,host,null,"Manual code")
            val callback=local.matchEntire(target) ?: return null
            val port=callback.groupValues[2].toInt()
            if(port !in 1024..65535 || callback.groupValues[3] !in provider.paths) return null
            // OpenAI Sign in with ChatGPT uses a registered IPv4 literal and an
            // ephemeral port. Older Codex clients use localhost on port 1455.
            if(endpoint==SIWC && callback.groupValues[1]!="127.0.0.1") return null
            return BrowserAuth(url,provider.label,host,port,"Local callback")
        }
    }
}
