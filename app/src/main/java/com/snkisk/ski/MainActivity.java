package com.snkisk.ski;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.hardware.*;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.nio.file.*;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.Executors;
import java.util.concurrent.ExecutorService;

public final class MainActivity extends Activity implements SensorEventListener {
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();
    private final Map<Integer,String> names = new LinkedHashMap<>();
    private final Map<Integer,TextView> rows = new LinkedHashMap<>();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final HandlerThread worker = new HandlerThread("motion");
    private Handler recorder;
    private SensorManager sensors;
    private Session session; // Recorder thread only.
    private LinearLayout page, history;
    private Button action;
    private TextView title, message;
    private boolean active;
    private String selected;
    private static final int INK = 0xff102e43, TEAL = 0xff00665f, RED = 0xffa52c19;

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private TextView label(String value, int size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setPadding(0, dp(6), 0, dp(6));
        page.addView(view);
        return view;
    }

    private Button button(LinearLayout parent, String text, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(TEAL);
        b.setOnClickListener(listener);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(10);
        parent.addView(b, params);
        return b;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (saved != null) selected = saved.getString("selected");
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        worker.start();
        recorder = new Handler(worker.getLooper());
        sensors = getSystemService(SensorManager.class);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(0xfff1f7fa);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(24), dp(24), dp(24), dp(32));
        scroll.addView(page);
        setContentView(scroll);
        label("SKI MOTION    /    室内テスト", 15, TEAL).setLetterSpacing(.08f);
        title = label("計測の準備", 32, INK);
        title.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        label("安全な場所で停止して操作してください。画面を閉じると記録は中断します。", 16, INK);
        action = button(page, "記録を開始", v -> {
            if (active) stop("stopped");
            else {
                active = true;
                history.removeAllViews();
                action.setText("記録を終了");
                action.setBackgroundColor(RED);
                title.setText("受信待ち");
                message.setText("受信状況を確認中");
                recorder.post(this::begin);
            }
        });
        action.setMinHeight(dp(62));
        message = label("位置情報は取得しません", 14, TEAL);
        label("モーションセンサー", 20, INK);
        add(Sensor.TYPE_ACCELEROMETER, "accelerometer", "加速度");
        add(Sensor.TYPE_GYROSCOPE, "gyroscope", "角速度");
        add(Sensor.TYPE_ROTATION_VECTOR, "rotation-vector", "回転ベクトル");
        add(Sensor.TYPE_GAME_ROTATION_VECTOR, "game-rotation-vector", "相対回転");
        add(Sensor.TYPE_GRAVITY, "gravity", "重力");
        add(Sensor.TYPE_LINEAR_ACCELERATION, "linear-acceleration", "線形加速度");
        add(Sensor.TYPE_MAGNETIC_FIELD, "magnetometer", "磁場");
        add(Sensor.TYPE_PRESSURE, "pressure", "気圧");
        label("記録履歴", 20, INK);
        history = new LinearLayout(this);
        history.setOrientation(LinearLayout.VERTICAL);
        page.addView(history);
        refresh();
    }

    private void add(int type, String name, String display) {
        names.put(type, name);
        TextView row = label("", 16, INK);
        row.setTag(display);
        rows.put(type, row);
        row.setText(display + "　　" + (sensors.getDefaultSensor(type) == null ? "非搭載" : "利用可"));
    }

    private void begin() {
        try {
            session = new Session(getFilesDir().toPath(), SystemClock.elapsedRealtimeNanos(), Instant.now());
            Map<String,String> capabilities = new LinkedHashMap<>();
            for (int type : names.keySet()) {
                Sensor sensor = sensors.getDefaultSensor(type);
                boolean registered = false;
                if (sensor != null) {
                    try { registered = sensors.registerListener(this, sensor, 20000, recorder); }
                    catch (SecurityException ignored) { /* Report failed registration. */ }
                }
                capabilities.put(names.get(type), sensor == null ? "unsupported" : registered ? "active" : "failed");
            }
            session.configure(capabilities);
            tick.run();
        } catch (IOException e) { finishSession("error"); }
    }

    private final Runnable tick = new Runnable() {
        public void run() {
            if (session == null) return;
            long now = SystemClock.elapsedRealtimeNanos();
            try { session.checkpoint(now); }
            catch (IOException e) { finishSession("error"); return; }
            long seconds = (now - session.start) / 1_000_000_000L;
            Map<Integer,String> states = new LinkedHashMap<>();
            for (int type : names.keySet()) {
                states.put(type, sensors.getDefaultSensor(type) == null ? "非搭載"
                        : session.state(names.get(type), now));
            }
            ui.post(() -> {
                title.setText(String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60));
                boolean receiving = states.values().stream().anyMatch(v -> v.contains(" 件"));
                message.setText(receiving ? "端末内に保存中" : "データを受信していません");
                message.setTextColor(receiving ? TEAL : RED);
                states.forEach((type, state) -> {
                    TextView row = rows.get(type);
                    row.setText(row.getTag() + "　　" + state);
                    row.setTextColor(state.contains("なし") || state.contains("失敗") ? RED : INK);
                });
            });
            recorder.postDelayed(this, 500);
        }
    };

    @Override public void onSensorChanged(SensorEvent event) {
        if (session == null) return;
        try {
            session.sample(names.get(event.sensor.getType()), event.timestamp,
                    SystemClock.elapsedRealtimeNanos(), Instant.now(), event.accuracy, event.values);
        } catch (IOException e) { finishSession("error"); }
    }
    @Override public void onAccuracyChanged(Sensor sensor, int accuracy) {}

    private void stop(String reason) {
        if (!active) return;
        action.setEnabled(false);
        recorder.post(() -> { if (session != null) finishSession(reason); });
    }

    private void finishSession(String reason) {
        recorder.removeCallbacks(tick);
        sensors.unregisterListener(this);
        boolean failed = reason.equals("error");
        Map<Integer,String> totals = new LinkedHashMap<>();
        if (session != null) {
            for (int type : names.keySet()) {
                if (sensors.getDefaultSensor(type) != null)
                    totals.put(type, session.state(names.get(type), SystemClock.elapsedRealtimeNanos()));
            }
        }
        try { if (session != null) session.finish(reason); }
        catch (IOException e) { failed = true; }
        session = null;
        String result = failed ? "記録エラー" : reason.equals("stopped") ? "記録終了" : "記録中断";
        ui.post(() -> {
            active = false;
            totals.forEach((type, state) -> {
                TextView row = rows.get(type);
                row.setText(row.getTag() + "　　" + state);
                row.setTextColor(INK);
            });
            title.setText(result);
            action.setText("記録を開始");
            action.setBackgroundColor(TEAL);
            action.setEnabled(true);
            message.setTextColor(TEAL);
            message.setText(result.equals("記録エラー") ? "空き容量とセンサーを確認してください" : "履歴からZIPを保存できます");
            refresh();
        });
    }

    private void refresh() {
        history.removeAllViews();
        File[] dirs = getFilesDir().listFiles(f -> f.isDirectory() && f.getName().startsWith("ski-session-"));
        if (dirs == null || dirs.length == 0) {
            TextView empty = new TextView(this);
            empty.setText("保存した記録はありません");
            empty.setTextColor(INK);
            history.addView(empty);
            return;
        }
        Arrays.sort(dirs, Comparator.comparingLong(File::lastModified).reversed());
        for (File dir : dirs) {
            String stamp = android.text.format.DateFormat.format("MM/dd HH:mm:ss", dir.lastModified()).toString();
            String state = "未完了 ";
            try {
                String end = new String(Files.readAllBytes(new File(dir, "end.json").toPath()),
                        java.nio.charset.StandardCharsets.UTF_8);
                if (end.contains("stopped")) state = "";
                else if (end.contains("interrupted")) state = "中断 ";
                else state = "エラー ";
            } catch (IOException ignored) { /* Recover unfinished sessions too. */ }
            button(history, state + stamp + "　ZIPを保存", v -> {
                selected = dir.getName();
                startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT)
                        .addCategory(Intent.CATEGORY_OPENABLE).setType("application/zip")
                        .putExtra(Intent.EXTRA_TITLE, selected + ".zip"), 1);
            });
        }
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        out.putString("selected", selected);
        super.onSaveInstanceState(out);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != 1) return;
        String source = selected;
        selected = null;
        if (result != RESULT_OK || source == null || data == null || data.getData() == null) return;
        Uri target = data.getData();
        Path dir = getFilesDir().toPath().resolve(source);
        IO.execute(() -> {
            try {
                boolean writable = checkUriPermission(target, android.os.Process.myPid(),
                        android.os.Process.myUid(), Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
                        == PackageManager.PERMISSION_GRANTED;
                if (!ExportTarget.accepts(target.getScheme(), target.getAuthority(),
                        DocumentsContract.isDocumentUri(this, target), writable)) {
                    throw new IOException("Expected a writable document");
                }
                try (OutputStream out = getContentResolver().openOutputStream(target, "wt")) {
                    if (out == null) throw new IOException();
                    Session.export(dir, out);
                }
                ui.post(() -> message.setText("ZIPを保存しました"));
            } catch (IOException | RuntimeException e) {
                ui.post(() -> message.setText("ZIP保存失敗。元の記録は端末に残っています"));
            }
        });
    }

    @Override protected void onPause() { stop("interrupted"); super.onPause(); }
    @Override protected void onDestroy() { worker.quitSafely(); super.onDestroy(); }
}
