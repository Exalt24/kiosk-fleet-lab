package io.github.exalt24.kioskfleet;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;

/** Everything the tablet remembers across restarts and while the network is down. */
final class Store {
    static final String DEFAULT_SERVER = "http://10.0.2.2:8800"; // the emulator's name for the PC it runs on
    private final SharedPreferences p;
    final File media;

    Store(Context ctx) {
        p = ctx.getSharedPreferences("kiosk", Context.MODE_PRIVATE);
        media = new File(ctx.getFilesDir(), "media");
        media.mkdirs();
    }

    String server() { return p.getString("server", DEFAULT_SERVER); }
    void setServer(String s) { p.edit().putString("server", s).apply(); }
    String token() { return p.getString("token", ""); }
    String pairCode() { return p.getString("pair_code", ""); }
    long deviceId() { return p.getLong("device_id", 0); }

    void saveRegistration(long id, String token, String code) {
        p.edit().putLong("device_id", id).putString("token", token).putString("pair_code", code).remove("config").remove("etag").apply();
    }

    /** Back to a tablet that has never been paired (the server address is kept). */
    void reset() {
        String server = server();
        p.edit().clear().putString("server", server).apply();
        File[] files = media.listFiles();
        for (int i = 0; files != null && i < files.length; i++) files[i].delete();
    }

    void clearRegistration() { p.edit().remove("token").remove("config").remove("etag").apply(); }

    JSONObject config() {
        try { String s = p.getString("config", null); return s == null ? null : new JSONObject(s); }
        catch (JSONException e) { return null; }
    }
    String etag() { return p.getString("etag", null); }
    void saveConfig(String json, String etag) { p.edit().putString("config", json).putString("etag", etag).apply(); }

    // ---- impressions waiting to be sent: kept on disk so a power cut or a day offline loses nothing
    synchronized void addEvent(JSONObject e) {
        try {
            JSONArray a = new JSONArray(p.getString("events", "[]"));
            if (a.length() >= 2000) { JSONArray t = new JSONArray(); for (int i = 500; i < a.length(); i++) t.put(a.get(i)); a = t; }
            a.put(e);
            p.edit().putString("events", a.toString()).apply();
        } catch (JSONException ignored) { }
    }

    synchronized JSONArray pendingEvents(int max) {
        try {
            JSONArray a = new JSONArray(p.getString("events", "[]")), out = new JSONArray();
            for (int i = 0; i < Math.min(max, a.length()); i++) out.put(a.get(i));
            return out;
        } catch (JSONException e) { return new JSONArray(); }
    }

    synchronized void dropEvents(int n) {
        try {
            JSONArray a = new JSONArray(p.getString("events", "[]")), rest = new JSONArray();
            for (int i = n; i < a.length(); i++) rest.put(a.get(i));
            p.edit().putString("events", rest.toString()).apply();
        } catch (JSONException ignored) { }
    }

    File slideImage(long id) { return new File(media, "s" + id + ".png"); }
    File slideVideo(long id) { return new File(media, "s" + id + ".mp4"); }
    File slideQr(long id) { return new File(media, "q" + id + ".png"); }
    File pairQr() { return new File(media, "pair.png"); }

    static void write(File f, byte[] data) throws IOException {
        File tmp = new File(f.getPath() + ".part");
        try (FileOutputStream o = new FileOutputStream(tmp)) { o.write(data); }
        if (!tmp.renameTo(f)) throw new IOException("rename failed for " + f);
    }
}
