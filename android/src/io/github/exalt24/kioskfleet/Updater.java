package io.github.exalt24.kioskfleet;

import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.security.MessageDigest;

/** Downloads the release the server names, checks its SHA-256, then installs it with PackageInstaller. */
final class Updater {
    private Updater() {}

    static String sha256(File f) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(f)) {
            byte[] b = new byte[65536];
            int n;
            while ((n = in.read(b)) > 0) md.update(b, 0, n);
        }
        StringBuilder sb = new StringBuilder();
        for (byte x : md.digest()) sb.append(String.format("%02x", x));
        return sb.toString();
    }

    /** Returns null when the install was handed to the system, or the reason it was not. */
    static String run(Context c, Store store, long wantVersion, String wantSha) {
        try {
            File apk = new File(c.getCacheDir(), "update.apk");
            Api.Resp r = Api.call(store.server(), "GET", "/api/device/app.apk", store.token(), null, null);
            if (r.code != 200) return "download refused: HTTP " + r.code;
            Store.write(apk, r.body);
            String got = sha256(apk);
            if (!got.equals(wantSha)) { apk.delete(); return "checksum mismatch, file discarded"; }
            PackageInstaller pi = c.getPackageManager().getPackageInstaller();
            PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(c.getPackageName());
            if (Build.VERSION.SDK_INT >= 31) params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
            int id = pi.createSession(params);
            try (PackageInstaller.Session s = pi.openSession(id)) {
                try (OutputStream out = s.openWrite("base.apk", 0, apk.length()); InputStream in = new FileInputStream(apk)) {
                    byte[] b = new byte[65536];
                    int n;
                    while ((n = in.read(b)) > 0) out.write(b, 0, n);
                    s.fsync(out);
                }
                Intent cb = new Intent(c, InstallResult.class);
                PendingIntent pend = PendingIntent.getBroadcast(c, id, cb, PendingIntent.FLAG_MUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
                s.commit(pend.getIntentSender());
            }
            return null;
        } catch (IOException e) {
            return "network: " + e.getClass().getSimpleName();
        } catch (Exception e) {
            return "install error: " + e;
        }
    }
}
