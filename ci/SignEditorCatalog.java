// SPDX-License-Identifier: GPL-3.0-or-later
// Main-only release job. The keystore is decoded in memory and never exported.
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.Signature;
import java.util.Base64;
import java.util.HexFormat;

class SignEditorCatalog {
    public static void main(String[] args) throws Exception {
        if (!"Ragnarok93/Luminux".equals(System.getenv("GITHUB_REPOSITORY"))
                || !"refs/heads/main".equals(System.getenv("GITHUB_REF"))
                || !"push".equals(System.getenv("GITHUB_EVENT_NAME"))) {
            throw new IllegalStateException("Unexpected signing context");
        }
        var keys = KeyStore.getInstance("PKCS12");
        var password = System.getenv("STORE_PASS").toCharArray();
        var bytes = Base64.getMimeDecoder().decode(System.getenv("STORE_DATA"));
        keys.load(new ByteArrayInputStream(bytes), password);
        var cert = keys.getCertificate("luminux").getEncoded();
        String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(cert));
        if (!digest.equals("1f543e778022697014f2fcb9400f9d24c32af4bf46b489b071a817fa4ce12478")) {
            throw new IllegalStateException("Unexpected signing certificate");
        }
        byte[] data = Files.readAllBytes(Path.of("catalog.payload"));
        if (data.length > 393216 || data.length < 64) throw new IllegalArgumentException("Catalog size");
        var signature = Signature.getInstance("SHA256withRSA");
        signature.initSign((PrivateKey) keys.getKey("luminux", password));
        signature.update("Luminux Cutefish editor catalog v1\n".getBytes(StandardCharsets.US_ASCII));
        signature.update(data);
        Files.write(Path.of("catalog.sig"), signature.sign());
    }
}
