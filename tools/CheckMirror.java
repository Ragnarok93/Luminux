package app.luminux.android;
import java.io.File;
import java.nio.file.Files;

public final class CheckMirror {
    public static void main(String[] args) throws Exception {
        File dir = new File(args[0]);
        AlpineMirror mirror = new AlpineMirror(dir);
        Thread worker = new Thread(mirror);
        worker.start();
        while (worker.isAlive() && !new File(dir,"stop").exists()) Thread.sleep(150);
        mirror.stop();
        worker.join();
        if (new File(dir,"failed").exists()) throw new AssertionError(Files.readString(new File(dir,"failed").toPath()));
    }
}
