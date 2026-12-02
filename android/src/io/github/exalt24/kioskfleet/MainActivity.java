package io.github.exalt24.kioskfleet;

import android.app.Activity;
import android.app.ActivityManager;
import android.app.admin.DevicePolicyManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.VideoView;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.util.HashSet;
import java.util.Set;
import java.util.TimeZone;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The whole tablet: pairing screen, slideshow, offline cache, event queue and the sync loop.
 * Content is only ever read from the cached config, so a dead network changes nothing on screen.
 */
public class MainActivity extends Activity {
    private static final String TAG = "KioskFleet";
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService net = Executors.newSingleThreadExecutor();
    private Store store;
    private FrameLayout root;
    private ImageView image, qr;
    private VideoView video;
    private LinearLayout textBox;
    private TextView title, body, status;
    private int cursor = 0;
    private long shownId = 0, shownAt = 0;
    private volatile boolean offline = false;
    private volatile String lastUpdateNote = "";
    private boolean started = false;
    private JSONArray games = new JSONArray();
    private FrameLayout gameLayer;
    private TextView hint;
    private String gameId = "";
    private long gameStartedAt = 0, gameIdleMs = 30000;
    private final Runnable idleExit = this::closeGame;
    private final ExecutorService pay = Executors.newSingleThreadExecutor();
    private volatile String buyId = "";
    private final java.util.HashMap<String, Long> passUntil = new java.util.HashMap<>();
    private final Runnable passEnd = () -> { Log.i(TAG, "pass expired"); passUntil.clear(); closeGame(); };
    private final Runnable tick = this::showNext;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        store = new Store(this);
        applyIntent(getIntent());
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        buildViews();
        Log.i(TAG, "policy: " + KioskAdmin.apply(this));
    }

    /** Set up by whoever installs the tablet: adb shell am start --es server http://... [--ez reset true]. */
    private void applyIntent(Intent i) {
        if (i.getBooleanExtra("reset", false)) store.reset();
        String server = i.getStringExtra("server");
        if (server != null && !server.isEmpty() && !server.equals(store.server())) { store.setServer(server); store.clearRegistration(); }
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        applyIntent(i);
        ui.post(tick);
        scheduleSync(0);
    }

    private int dp(int v) { return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()); }

    private void buildViews() {
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        image = new ImageView(this);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        textBox = new LinearLayout(this);
        textBox.setOrientation(LinearLayout.VERTICAL);
        textBox.setGravity(Gravity.CENTER);
        textBox.setPadding(dp(48), dp(32), dp(48), dp(32));
        textBox.setClipToPadding(false);
        title = new TextView(this);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 44);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER);
        body = new TextView(this);
        body.setTextSize(TypedValue.COMPLEX_UNIT_SP, 24);
        body.setGravity(Gravity.CENTER);
        body.setPadding(0, dp(16), 0, 0);
        textBox.addView(title);
        textBox.addView(body);
        qr = new ImageView(this);
        qr.setBackgroundColor(Color.WHITE);
        qr.setPadding(dp(6), dp(6), dp(6), dp(6));
        status = new TextView(this);
        status.setTextColor(Color.argb(160, 255, 255, 255));
        status.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        status.setPadding(dp(8), dp(4), dp(8), dp(4));
        root.addView(image, new FrameLayout.LayoutParams(-1, -1));
        video = new VideoView(this);
        root.addView(video, new FrameLayout.LayoutParams(-1, -1, Gravity.CENTER));
        video.setVisibility(View.GONE);
        root.addView(textBox, new FrameLayout.LayoutParams(-1, -1));
        FrameLayout.LayoutParams qp = new FrameLayout.LayoutParams(dp(110), dp(110), Gravity.BOTTOM | Gravity.END);
        qp.setMargins(0, 0, dp(16), dp(16));
        root.addView(qr, qp);
        root.addView(status, new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.START));
        hint = new TextView(this);
        hint.setText("Touch to play");
        hint.setTextColor(Color.WHITE);
        hint.setBackgroundColor(Color.argb(150, 0, 0, 0));
        hint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        hint.setPadding(dp(12), dp(6), dp(12), dp(6));
        FrameLayout.LayoutParams hp = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.START);
        hp.setMargins(dp(16), 0, 0, dp(16));
        root.addView(hint, hp);
        hint.setVisibility(View.GONE);
        gameLayer = new FrameLayout(this);
        gameLayer.setBackgroundColor(Color.parseColor("#101820"));
        gameLayer.setClickable(true);
        root.addView(gameLayer, new FrameLayout.LayoutParams(-1, -1));
        gameLayer.setVisibility(View.GONE);
        setContentView(root);
        qr.setVisibility(View.GONE);
        image.setVisibility(View.GONE);
    }

    @Override
    protected void onResume() {
        super.onResume();
        hideSystemUi();
        enterLockTask();
        if (!started) { started = true; scheduleSync(0); ui.post(this::showNext); }
    }

    private void hideSystemUi() {
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) hideSystemUi();
    }

    private void enterLockTask() {
        DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
        ActivityManager am = (ActivityManager) getSystemService(Context.ACTIVITY_SERVICE);
        if (dpm.isLockTaskPermitted(getPackageName()) && am.getLockTaskModeState() == ActivityManager.LOCK_TASK_MODE_NONE) {
            startLockTask();
        }
    }

    @Override
    public void onBackPressed() { /* customers cannot leave */ }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (e.getAction() == MotionEvent.ACTION_DOWN && gameLayer.getVisibility() != View.VISIBLE) {
            if (shownId != 0) record(shownId, "touch", 0);
            if (games.length() > 0) openMenu();
        }
        return true;
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent e) {
        if (e.getAction() == MotionEvent.ACTION_DOWN && gameLayer.getVisibility() == View.VISIBLE) armIdle();
        return super.dispatchTouchEvent(e);
    }

    // ------------------------------------------------------------------ games (UI thread only)
    private void armIdle() {
        ui.removeCallbacks(idleExit);
        ui.postDelayed(idleExit, gameIdleMs); // nobody touching for a while: back to the slideshow
    }

    private void openMenu() {
        closeGame();
        LinearLayout menu = new LinearLayout(this);
        menu.setOrientation(LinearLayout.VERTICAL);
        menu.setGravity(Gravity.CENTER);
        TextView t = new TextView(this);
        t.setText("Play a game");
        t.setTextColor(Color.WHITE);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, 32);
        t.setGravity(Gravity.CENTER);
        menu.addView(t);
        for (int i = 0; i < games.length(); i++) {
            final JSONObject g = games.optJSONObject(i);
            if (g == null) continue;
            Button b = new Button(this);
            b.setAllCaps(false);
            int cents = g.optInt("price_cents");
            b.setText(g.optString("title") + (cents > 0 ? " (" + money(cents) + ")" : ""));
            b.setOnClickListener(v -> chooseGame(g));
            menu.addView(b);
        }
        Button back = new Button(this);
        back.setAllCaps(false);
        back.setText("Back to slides");
        back.setOnClickListener(v -> closeGame());
        menu.addView(back);
        gameLayer.removeAllViews();
        gameLayer.addView(menu, new FrameLayout.LayoutParams(-1, -1));
        gameLayer.setVisibility(View.VISIBLE);
        hint.setVisibility(View.GONE);
        armIdle();
    }

    private static String money(int cents) { return String.format(java.util.Locale.US, "$%.2f", cents / 100.0); }

    /** A free game opens at once; a priced one opens while the customer's pass is running, or after they pay from a phone. */
    private void chooseGame(JSONObject g) {
        String id = g.optString("id");
        if (g.optInt("price_cents") <= 0) { passUntil.remove(id); startGame(id); return; }
        Long until = passUntil.get(id);
        if (until != null && until > System.currentTimeMillis()) startGame(id); else startPurchase(g);
    }

    private TextView line(String text, int sp, String desc) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextColor(Color.WHITE);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setGravity(Gravity.CENTER);
        if (desc != null) t.setContentDescription(desc);
        return t;
    }

    private void showPurchase(String title, Bitmap code, String status) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.addView(line(title, 28, null));
        if (code != null) {
            ImageView iv = new ImageView(this);
            iv.setImageBitmap(code);
            iv.setBackgroundColor(Color.WHITE);
            iv.setPadding(dp(8), dp(8), dp(8), dp(8));
            iv.setContentDescription("payment QR code");
            box.addView(iv, new LinearLayout.LayoutParams(dp(210), dp(210)));
        }
        box.addView(line(status, 20, null));
        Button cancel = new Button(this);
        cancel.setAllCaps(false);
        cancel.setText("Cancel");
        cancel.setOnClickListener(v -> openMenu());
        box.addView(cancel);
        gameLayer.removeAllViews();
        gameLayer.addView(box, new FrameLayout.LayoutParams(-1, -1));
        gameLayer.setVisibility(View.VISIBLE);
        armIdle();
    }

    /** Asks the server for a purchase, shows its QR code and polls until the customer's phone has paid (own thread: the sync loop is not held up). */
    private void startPurchase(JSONObject g) {
        final String gid = g.optString("id"), title = g.optString("title") + " " + money(g.optInt("price_cents"));
        showPurchase(title, null, "Contacting the server...");
        buyId = "starting";
        pay.execute(() -> {
            try {
                Api.Resp r = Api.call(store.server(), "POST", "/api/device/purchases", store.token(),
                        new JSONObject().put("game", gid).toString().getBytes("UTF-8"), null);
                if (r.code != 201) { ui.post(() -> showPurchase(title, null, "Payment is not available right now")); return; }
                final String id = new JSONObject(r.text()).getString("id");
                Api.Resp q = Api.call(store.server(), "GET", "/api/device/purchases/" + id + "/qr.png", store.token(), null, null);
                final Bitmap bmp = BitmapFactory.decodeByteArray(q.body, 0, q.body.length);
                if (!buyId.equals("starting")) return; // cancelled while the server answered
                buyId = id;
                ui.post(() -> showPurchase(title, bmp, "Scan with your phone to pay"));
                for (int waited = 0; waited < 300 && id.equals(buyId); waited += 2) {
                    Thread.sleep(2000);
                    if (!id.equals(buyId)) return;
                    Api.Resp p = Api.call(store.server(), "GET", "/api/device/purchases/" + id, store.token(), null, null);
                    if (p.code != 200) continue;
                    JSONObject o = new JSONObject(p.text());
                    if (o.optString("status").equals("paid")) {
                        final long until = System.currentTimeMillis() + o.optLong("seconds_left") * 1000L;
                        ui.post(() -> { if (!id.equals(buyId)) return; buyId = ""; passUntil.put(gid, until); startGame(gid); });
                        return;
                    }
                    if (o.optString("status").equals("expired")) break;
                }
                ui.post(() -> { if (id.equals(buyId)) openMenu(); });
            } catch (java.io.IOException e) {
                ui.post(() -> showPurchase(title, null, "Needs a connection. Please try again."));
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            } catch (Exception e) {
                Log.e(TAG, "purchase", e);
            }
        });
    }

    private void startGame(String id) {
        recordGame();
        gameId = id;
        ui.removeCallbacks(passEnd);
        Long until = passUntil.get(id);
        if (until != null) { // a paid pass: the session ends by itself when it runs out
            long left = until - System.currentTimeMillis();
            if (left <= 0) { passUntil.remove(id); openMenu(); return; }
            ui.postDelayed(passEnd, left);
        }
        gameStartedAt = System.currentTimeMillis();
        Runnable again = () -> startGame(id);
        View game = id.equals("memory") ? Games.memory(this, dp(100), again) : Games.ticTacToe(this, dp(110), again);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.addView(game);
        LinearLayout bar = new LinearLayout(this);
        bar.setGravity(Gravity.CENTER);
        Button menuBtn = new Button(this);
        menuBtn.setAllCaps(false);
        menuBtn.setText("Games");
        menuBtn.setOnClickListener(v -> openMenu());
        Button back = new Button(this);
        back.setAllCaps(false);
        back.setText("Back to slides");
        back.setOnClickListener(v -> closeGame());
        bar.addView(menuBtn);
        bar.addView(back);
        box.addView(bar);
        gameLayer.removeAllViews();
        gameLayer.addView(box, new FrameLayout.LayoutParams(-1, -1));
        armIdle();
    }

    /** One 'game' event per play, sent with the same queue as impressions, so a dead network loses nothing. */
    private void recordGame() {
        if (gameId.isEmpty()) return;
        try {
            store.addEvent(new JSONObject().put("eid", UUID.randomUUID().toString()).put("slide_id", 0).put("kind", "game")
                    .put("game", gameId).put("at", System.currentTimeMillis() / 1000)
                    .put("duration_ms", System.currentTimeMillis() - gameStartedAt));
        } catch (JSONException ignored) { }
        gameId = "";
    }

    private void closeGame() {
        buyId = "";
        ui.removeCallbacks(idleExit);
        ui.removeCallbacks(passEnd);
        recordGame();
        gameLayer.removeAllViews();
        gameLayer.setVisibility(View.GONE);
        hint.setVisibility(games.length() > 0 ? View.VISIBLE : View.GONE);
    }

    // ------------------------------------------------------------------ slideshow (UI thread only)
    private JSONArray activeSlides(JSONObject cfg) {
        JSONArray out = new JSONArray();
        long now = System.currentTimeMillis() / 1000;
        int tz = TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60000;
        JSONArray all = cfg.optJSONArray("slides");
        for (int i = 0; all != null && i < all.length(); i++) {
            JSONObject s = all.optJSONObject(i);
            if (s == null) continue;
            boolean on = Schedule.active(s.optLong("start_at"), s.optLong("end_at"), s.optInt("days"),
                    s.optInt("minute_from"), s.optInt("minute_to"), now, tz);
            boolean ready = (!s.optBoolean("has_image") || store.slideImage(s.optLong("id")).exists())
                    && (!s.optBoolean("has_video") || store.slideVideo(s.optLong("id")).exists()); // not downloaded yet: skip, never show a blank
            if (on && ready) out.put(s);
        }
        return out;
    }

    private void closeImpression() {
        if (shownId != 0) record(shownId, "impression", System.currentTimeMillis() - shownAt);
        shownId = 0;
    }

    private void record(long slideId, String kind, long durationMs) {
        try {
            store.addEvent(new JSONObject().put("eid", UUID.randomUUID().toString()).put("slide_id", slideId)
                    .put("kind", kind).put("at", System.currentTimeMillis() / 1000).put("duration_ms", durationMs));
        } catch (JSONException ignored) { }
    }

    private void showNext() {
        ui.removeCallbacks(tick);
        if (gameLayer.getVisibility() == View.VISIBLE) { ui.postDelayed(tick, 1000); return; } // a customer is playing: the slideshow waits
        enterLockTask(); // self-healing: if the system dropped lock task mode, take it back on the next slide change
        closeImpression();
        JSONObject cfg = store.config();
        String state = cfg == null ? "starting" : cfg.optString("state");
        games = cfg != null && state.equals("active") && cfg.optJSONArray("games") != null ? cfg.optJSONArray("games") : new JSONArray();
        gameIdleMs = (cfg == null ? 30 : Math.max(5, cfg.optInt("game_idle_s", 30))) * 1000L;
        hint.setVisibility(games.length() > 0 ? View.VISIBLE : View.GONE);
        long delayMs = 3000;
        status.setText(offline ? "offline, showing saved content" : "");
        if (cfg == null) {
            showMessage("Starting...", "");
        } else if (state.equals("pending")) {
            showPairing(cfg.optString("pair_code", store.pairCode()));
        } else if (state.equals("deactivated") || state.equals("suspended")) {
            showMessage("This tablet is switched off", "Please ask the venue staff.");
        } else {
            JSONArray slides = activeSlides(cfg);
            if (slides.length() == 0) {
                showMessage("Welcome", "");
            } else {
                JSONObject s = slides.optJSONObject(cursor++ % slides.length());
                showSlide(s);
                delayMs = Math.max(3, s.optInt("duration_s", 8)) * 1000L;
                shownId = s.optLong("id");
                shownAt = System.currentTimeMillis();
            }
        }
        ui.postDelayed(tick, delayMs);
    }

    private void hideVideo() {
        if (video.getVisibility() == View.VISIBLE) { video.stopPlayback(); video.setVisibility(View.GONE); }
    }

    private void showSlide(JSONObject s) {
        hideVideo();
        qr.setVisibility(View.GONE);
        ViewGroupFix.enlarge(qr, dp(110));
        ((FrameLayout.LayoutParams) qr.getLayoutParams()).gravity = Gravity.BOTTOM | Gravity.END;
        File q = store.slideQr(s.optLong("id"));
        if (!s.optString("qr_url").isEmpty() && q.exists()) {
            qr.setImageBitmap(BitmapFactory.decodeFile(q.getPath()));
            qr.setContentDescription("QR code for " + s.optString("title"));
            qr.setVisibility(View.VISIBLE);
        }
        if (s.optBoolean("has_video")) {
            image.setVisibility(View.GONE);
            textBox.setVisibility(View.GONE);
            root.setBackgroundColor(Color.BLACK);
            video.setVisibility(View.VISIBLE);
            video.setVideoPath(store.slideVideo(s.optLong("id")).getPath());
            video.setContentDescription(s.optString("title"));
            video.setOnPreparedListener(mp -> { mp.setVolume(0f, 0f); mp.setLooping(true); }); // silent loop: it is a table, not a TV
            video.setOnErrorListener((mp, what, extra) -> { Log.w(TAG, "video error " + what + "/" + extra); return true; });
            video.start();
            Log.i(TAG, "video slide " + s.optLong("id"));
            return;
        }
        if (s.optBoolean("has_image")) {
            Bitmap bmp = BitmapFactory.decodeFile(store.slideImage(s.optLong("id")).getPath());
            image.setImageBitmap(bmp);
            image.setContentDescription(s.optString("title"));
            image.setVisibility(View.VISIBLE);
            textBox.setVisibility(View.GONE);
            root.setBackgroundColor(parse(s.optString("bg"), Color.BLACK));
        } else {
            image.setVisibility(View.GONE);
            textBox.setVisibility(View.VISIBLE);
            root.setBackgroundColor(parse(s.optString("bg"), Color.BLACK));
            int fg = parse(s.optString("fg"), Color.WHITE);
            title.setTextColor(fg);
            body.setTextColor(fg);
            title.setText(s.optString("title"));
            body.setText(s.optString("body"));
        }
    }

    private void showMessage(String t, String b) {
        hideVideo();
        image.setVisibility(View.GONE);
        qr.setVisibility(View.GONE);
        textBox.setVisibility(View.VISIBLE);
        root.setBackgroundColor(Color.parseColor("#101820"));
        title.setTextColor(Color.WHITE);
        body.setTextColor(Color.WHITE);
        title.setText(t);
        body.setText(b);
    }

    private void showPairing(String code) {
        showMessage("Add this tablet", "Scan the code with your phone, or type  " + code);
        File f = store.pairQr();
        if (f.exists()) {
            qr.setImageBitmap(BitmapFactory.decodeFile(f.getPath()));
            qr.setVisibility(View.VISIBLE);
            ViewGroupFix.enlarge(qr, dp(200));
            ((FrameLayout.LayoutParams) qr.getLayoutParams()).gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        }
    }

    private static int parse(String hex, int fallback) {
        try { return Color.parseColor(hex); } catch (IllegalArgumentException e) { return fallback; }
    }

    // ------------------------------------------------------------------ sync loop (one background thread)
    private final Runnable syncTick = () -> { if (!net.isShutdown()) net.execute(this::syncOnce); };

    private void scheduleSync(long delayMs) {
        ui.removeCallbacks(syncTick); // one sync loop only, however many times it is asked to run now
        ui.postDelayed(syncTick, delayMs);
    }

    private void syncOnce() {
        long next = 5000;
        try {
            if (store.token().isEmpty()) register();
            Api.Resp r = Api.call(store.server(), "GET", "/api/device/config", store.token(), null, store.etag());
            offline = false;
            if (r.code == 401) {
                store.clearRegistration(); // the server forgot this tablet (an expired pairing code): start over
            } else if (r.code == 200) {
                JSONObject cfg = new JSONObject(r.text());
                String state = cfg.optString("state");
                if (state.equals("pending")) fetchPairQr();
                if (state.equals("active")) fetchMedia(cfg);
                store.saveConfig(r.text(), r.etag);
                Log.i(TAG, "config applied: state=" + state + " slides=" + cfg.optJSONArray("slides").length());
                ui.post(() -> { cursor = 0; showNext(); });
            }
            JSONObject cfg = store.config();
            if (cfg != null && cfg.optString("state").equals("active")) {
                heartbeat();
                flushEvents();
                maybeUpdate(cfg);
                next = cfg.optInt("heartbeat_s", 30) * 1000L;
            }
        } catch (java.io.IOException e) {
            offline = true;
            Log.i(TAG, "offline: " + e.getClass().getSimpleName());
            next = 10000;
        } catch (Exception e) {
            Log.e(TAG, "sync error", e);
        }
        ui.post(() -> status.setText(offline ? "offline, showing saved content" : ""));
        scheduleSync(next);
    }

    private void register() throws Exception {
        Api.Resp r = Api.call(store.server(), "POST", "/api/device/register", null, new byte[0], null);
        if (r.code != 200) throw new java.io.IOException("register HTTP " + r.code);
        JSONObject o = new JSONObject(r.text());
        store.saveRegistration(o.getLong("device_id"), o.getString("token"), o.getString("pair_code"));
        store.pairQr().delete();
    }

    private void fetchPairQr() throws Exception {
        if (store.pairQr().exists()) return;
        Api.Resp r = Api.call(store.server(), "GET", "/api/device/pair.png", store.token(), null, null);
        if (r.code == 200) Store.write(store.pairQr(), r.body);
    }

    private void fetchMedia(JSONObject cfg) throws Exception {
        Set<String> keep = new HashSet<>();
        JSONArray slides = cfg.getJSONArray("slides");
        for (int i = 0; i < slides.length(); i++) {
            JSONObject s = slides.getJSONObject(i);
            long id = s.getLong("id");
            if (s.optBoolean("has_image")) {
                File f = store.slideImage(id);
                keep.add(f.getName());
                if (!f.exists()) {
                    Api.Resp r = Api.call(store.server(), "GET", "/api/device/media/" + id + ".png", store.token(), null, null);
                    if (r.code == 200) Store.write(f, r.body);
                }
            }
            if (s.optBoolean("has_video")) {
                File f = store.slideVideo(id);
                keep.add(f.getName());
                if (!f.exists()) {
                    Api.Resp r = Api.call(store.server(), "GET", "/api/device/media/" + id + ".mp4", store.token(), null, null);
                    if (r.code == 200) Store.write(f, r.body);
                }
            }
            if (!s.optString("qr_url").isEmpty()) {
                File f = store.slideQr(id);
                keep.add(f.getName());
                if (!f.exists()) {
                    Api.Resp r = Api.call(store.server(), "GET", "/api/device/slide_qr/" + id + ".png", store.token(), null, null);
                    if (r.code == 200) Store.write(f, r.body);
                }
            }
        }
        File[] files = store.media.listFiles();
        for (int i = 0; files != null && i < files.length; i++) {
            if (!keep.contains(files[i].getName())) files[i].delete(); // removed slides free their space
        }
    }

    private void heartbeat() throws Exception {
        JSONObject o = new JSONObject().put("app_version", currentVersion()).put("current_slide", shownId);
        Api.call(store.server(), "POST", "/api/device/heartbeat", store.token(), o.toString().getBytes("UTF-8"), null);
    }

    private void flushEvents() throws Exception {
        JSONArray batch = store.pendingEvents(200);
        if (batch.length() == 0) return;
        Api.Resp r = Api.call(store.server(), "POST", "/api/device/events", store.token(), batch.toString().getBytes("UTF-8"), null);
        if (r.code == 200) store.dropEvents(batch.length());   // only after the server said yes: an offline day keeps the queue
        else if (r.code == 422) store.dropEvents(batch.length()); // malformed rows would block the queue forever
    }

    private int currentVersion() throws Exception {
        return (int) getPackageManager().getPackageInfo(getPackageName(), 0).getLongVersionCode();
    }

    private void maybeUpdate(JSONObject cfg) throws Exception {
        JSONObject app = cfg.optJSONObject("app");
        if (app == null || app.optInt("version_code") <= currentVersion()) return;
        String note = "update " + app.optInt("version_code");
        if (note.equals(lastUpdateNote)) return; // one attempt per release per run; the next start tries again
        lastUpdateNote = note;
        Log.i(TAG, "installing " + note);
        String problem = Updater.run(this, store, app.optInt("version_code"), app.optString("sha256"));
        Log.i(TAG, problem == null ? "update handed to the installer" : "update not installed: " + problem);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        ui.removeCallbacksAndMessages(null); // a queued sync must not outlive the executor it posts to
        closeImpression();
        net.shutdownNow();
        pay.shutdownNow();
    }

    /** Small helper kept here so the pairing code can grow the QR without a layout file. */
    static final class ViewGroupFix {
        static void enlarge(View v, int px) {
            android.view.ViewGroup.LayoutParams lp = v.getLayoutParams();
            lp.width = px;
            lp.height = px;
            v.setLayoutParams(lp);
        }
    }
}
