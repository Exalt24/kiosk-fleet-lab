package io.github.exalt24.kioskfleet;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.TimeZone;

/** Plain HTTP to the control server. Every call can throw IOException: the caller treats that as offline. */
final class Api {
    static final class Resp {
        int code;
        byte[] body = new byte[0];
        String etag;
        String text() { return new String(body, java.nio.charset.StandardCharsets.UTF_8); }
    }

    private Api() {}

    static Resp call(String base, String method, String path, String token, byte[] body, String etag) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(base + path).openConnection();
        c.setConnectTimeout(6000);
        c.setReadTimeout(20000);
        c.setRequestMethod(method);
        if (token != null && !token.isEmpty()) c.setRequestProperty("Authorization", "Bearer " + token);
        if (etag != null) c.setRequestProperty("If-None-Match", etag);
        int tz = TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60000;
        c.setRequestProperty("X-Tz-Offset-Min", Integer.toString(tz));
        if (body != null) {
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            try (OutputStream out = c.getOutputStream()) { out.write(body); }
        }
        Resp r = new Resp();
        r.code = c.getResponseCode();
        r.etag = c.getHeaderField("ETag");
        InputStream in = r.code >= 400 ? c.getErrorStream() : c.getInputStream();
        if (in != null) {
            try (InputStream i = in) {
                ByteArrayOutputStream buf = new ByteArrayOutputStream();
                byte[] chunk = new byte[16384];
                int n;
                while ((n = i.read(chunk)) > 0) buf.write(chunk, 0, n);
                r.body = buf.toByteArray();
            }
        }
        c.disconnect();
        return r;
    }
}
