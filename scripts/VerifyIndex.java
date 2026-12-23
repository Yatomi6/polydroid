import java.util.jar.JarFile;
import java.security.MessageDigest;
import java.util.HexFormat;

// JarFile verifies every byte before exposing the signed entry to the parser.
class VerifyIndex {
    public static void main(String[] args) throws Exception {
        try (JarFile jar = new JarFile(args[0], true)) {
            var entry = jar.getJarEntry("entry.json");
            if(entry == null || entry.getSize() > 2_000_000) throw new SecurityException("Index invalide");
            var bytes = jar.getInputStream(entry).readNBytes(2_000_001);
            var signers = entry.getCodeSigners();
            if (signers == null || signers.length != 1) throw new SecurityException("Signature manquante");
            var cert = signers[0].getSignerCertPath().getCertificates().get(0);
            var fp = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(cert.getEncoded()));
            if (!fp.equals(args[1])) throw new SecurityException("Certificat inconnu");
            System.out.write(bytes);
            System.out.flush();
        }
    }
}
