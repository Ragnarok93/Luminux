package app.luminux.android;

import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONException;

import java.io.*;
import java.net.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.Pattern;
import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLException;

import static java.nio.charset.StandardCharsets.UTF_8;
import static java.nio.file.LinkOption.NOFOLLOW_LINKS;

/** One private, short-lived local apk repository. Only Android performs network I/O.
 * The guest chooses package names via its solver, never arbitrary URLs or host paths. */
public final class AlpineMirror implements Runnable {
    private static final String[] SOURCES = {
        "https://dl-cdn.alpinelinux.org/alpine/v3.24/",
        "https://mirrors.edge.kernel.org/alpine/v3.24/"
    };
    private static final Pattern PACKAGE = Pattern.compile(
        "(main|community)/aarch64/[a-zA-Z0-9][a-zA-Z0-9+_.~-]{0,220}\\.apk");
    private static final long MB = 1024L * 1024;
    // Optional so the standalone ARM check can still run the exact mirror.
    public interface Cache {
        boolean restorePackage(String key, File target, long maxBytes);
        void storePackage(String key, File source, long maxBytes, String sha256);
    }
    private final Cache cache;
    private final Map<String,String> indexDigests = new HashMap<>();
    private final Map<String,String> downloaded = new ConcurrentHashMap<>();
    private final Path root;
    private final AtomicLong total = new AtomicLong();
    private volatile boolean stopped;
    private volatile int preferred;

    public AlpineMirror(File dir) throws IOException { this(dir, null); }

    public AlpineMirror(File dir, Cache cache) throws IOException {
        this.cache = cache;
        root = dir.toPath();
        for (String repo : new String[]{"main","community"}) {
            Files.createDirectory(root.resolve(repo));
            Files.createDirectory(root.resolve(repo + "/aarch64"));
        }
    }

    public File directory() { return root.toFile(); }

    public void stop() { stopped = true; }

    static Set<String> packages(String json) throws JSONException, IOException {
        JSONArray list = new JSONArray(json);
        if (list.length() > 4096) throw new IOException("Package plan too large");
        Set<String> result = new LinkedHashSet<>();
        for (int i=0; i<list.length(); i++) {
            JSONObject pkg = list.getJSONObject(i);
            JSONArray repos = pkg.optJSONArray("repositories");
            if (repos != null && repos.optString(0).endsWith("/installed")) continue;
            String url = pkg.getString("download-url");
            if (url.startsWith("file:")) url = url.substring(5);
            if (!url.startsWith("/tmp/") || !PACKAGE.matcher(url.substring(5)).matches())
                throw new IOException("Unsupported package path");
            result.add(url.substring(5));
        }
        return result;
    }

    private void check() throws InterruptedIOException {
        if (stopped || Thread.currentThread().isInterrupted()) throw new InterruptedIOException();
    }

    private void publish(String name, String value) throws IOException {
        check();
        Path temp = Files.createTempFile(root, "status-", ".tmp");
        try {
            Files.write(temp,value.getBytes(UTF_8),NOFOLLOW_LINKS);
            Files.move(temp,root.resolve(name),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
        } finally { Files.deleteIfExists(temp); }
    }

    private static MessageDigest sha256() {
        try { return MessageDigest.getInstance("SHA-256"); }
        catch (NoSuchAlgorithmException impossible) { throw new AssertionError(impossible); }
    }

    // Always retrieve fresh indexes. apk verifies both before emitting a plan.
    // Pin each archive to its exact repository snapshot, even for republished
    // packages with unchanged names. apk also checks archives during apk add.
    static String packageKey(String path, String indexDigest) {
        if (indexDigest == null || !PACKAGE.matcher(path).matches()) return null;
        return "apk:" + SOURCES[0] + path + "#" + indexDigest;
    }

    // Only publish new archives after apk accepted the signed index and
    // completed the transaction. A bad mirror response must not poison a retry.
    public void remember() {
        if (cache == null) return;
        for (Map.Entry<String,String> entry : downloaded.entrySet()) {
            String path = entry.getKey();
            Path target = root.resolve(path);
            if (!Files.isDirectory(root, NOFOLLOW_LINKS) ||
                !Files.isDirectory(target.getParent().getParent(), NOFOLLOW_LINKS) ||
                !Files.isDirectory(target.getParent(), NOFOLLOW_LINKS)) continue;
            String key = packageKey(path, indexDigests.get(path.substring(0,path.indexOf('/'))));
            if (key != null) cache.storePackage(key, target.toFile(), 256*MB, entry.getValue());
        }
    }

    private void download(String path) throws IOException {
        Path target = root.resolve(path);
        if (!Files.isDirectory(target.getParent().getParent(),NOFOLLOW_LINKS) ||
            !Files.isDirectory(target.getParent(),NOFOLLOW_LINKS)) throw new IOException("Missing staging folder");
        check();
        String repo = path.substring(0, path.indexOf('/'));
        String key = packageKey(path, indexDigests.get(repo));
        long max = path.endsWith(".apk") ? 256*MB : 32*MB;
        if (cache != null && key != null && cache.restorePackage(key, target.toFile(), max)) {
            check();
            long bytes = Files.size(target);
            if (bytes <= 0 || bytes > max || total.addAndGet(bytes) > 1024*MB ||
                root.toFile().getUsableSpace() < 128*MB)
                throw new FileSystemException("Download or storage limit");
            return;
        }
        int first = preferred;
        for (int attempt=0; attempt<SOURCES.length; attempt++) {
            check();
            int index = (first + attempt) % SOURCES.length;
            HttpsURLConnection conn = (HttpsURLConnection) new URL(SOURCES[index] + path).openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(12000);
            conn.setReadTimeout(25000);
            conn.setRequestProperty("Accept-Encoding","identity");
            Path part = Files.createTempFile(root,"fetch-",".part");
            try {
                if (conn.getResponseCode() != 200) throw new ProtocolException("Repository unavailable");
                long expected = conn.getContentLengthLong(), count = 0;
                MessageDigest digest = sha256();
                try (InputStream in = conn.getInputStream();
                     OutputStream out = Files.newOutputStream(part,StandardOpenOption.WRITE,NOFOLLOW_LINKS)) {
                    byte[] buffer = new byte[65536];
                    int n;
                    while ((n = in.read(buffer)) != -1) {
                        check();
                        count += n;
                        if (count > max || total.addAndGet(n) > 1024*MB ||
                            root.toFile().getUsableSpace() < 128*MB)
                            throw new FileSystemException("Download or storage limit");
                        digest.update(buffer,0,n);
                        out.write(buffer,0,n);
                    }
                }
                if (count == 0 || (expected >= 0 && count != expected)) throw new EOFException();
                check();
                StringBuilder sum = new StringBuilder(64);
                for (byte b : digest.digest()) sum.append(String.format(Locale.ROOT, "%02x", b));
                if (!path.endsWith(".apk")) indexDigests.put(repo, sum.toString());
                else if (cache != null && key != null) downloaded.put(path, sum.toString());
                check();
                Files.move(part,target);
                preferred = index;
                return;
            } catch (IOException e) {
                if (e instanceof FileSystemException || attempt+1 == SOURCES.length) throw e;
            } finally {
                conn.disconnect();
                Files.deleteIfExists(part);
            }
        }
    }

    private void await(String request) throws IOException, InterruptedException {
        while (!Files.isRegularFile(root.resolve(request),NOFOLLOW_LINKS)) {
            check();
            Thread.sleep(200);
        }
    }

    private String readPlan() throws IOException {
        Path plan = root.resolve("packages.request");
        try (InputStream in = Files.newInputStream(plan,NOFOLLOW_LINKS);
             ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int n;
            while ((n=in.read(buffer))!=-1) {
                if (bytes.size()+n > 2*MB) throw new IOException("Plan too large");
                bytes.write(buffer,0,n);
            }
            return new String(bytes.toByteArray(),UTF_8);
        }
    }

    @Override public void run() {
        ExecutorService pool = Executors.newFixedThreadPool(4);
        String phase = "index download";
        try {
            await("index.request");
            download("main/aarch64/APKINDEX.tar.gz");
            download("community/aarch64/APKINDEX.tar.gz");
            publish("index.ready","");
            await("packages.request");
            phase = "dependency list";
            Set<String> paths = packages(readPlan());
            phase = "package download";
            CompletionService<Void> queue = new ExecutorCompletionService<>(pool);
            for (String path : paths) queue.submit(() -> { download(path); return null; });
            for (int i=0; i<paths.size(); i++) {
                Future<Void> result;
                do {
                    check();
                    result = queue.poll(250,TimeUnit.MILLISECONDS);
                } while (result == null);
                result.get();
                publish("progress","Prepared " + (i+1) + " of " + paths.size() + " packages");
            }
            publish("packages.ready","");
        } catch (Exception error) {
            if (stopped) return;
            Throwable cause = error instanceof ExecutionException ? error.getCause() : error;
            String hint = cause instanceof FileSystemException ? "Check available internal storage." :
                cause instanceof SSLException ? "Check the phone clock and HTTPS connection." :
                cause instanceof UnknownHostException ? "Check the phone’s DNS and connection." :
                "Check the connection and retry.";
            try {
                publish("failed","Alpine " + phase + " failed (" + cause.getClass().getSimpleName() +
                    "). " + hint + "\nNo packages were installed by this attempt.\n");
            } catch (IOException ignored) { /* Guest also enforces a stall timeout. */ }
        } finally {
            pool.shutdownNow();
            try { pool.awaitTermination(45,TimeUnit.SECONDS); }
            catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }
    }
}
