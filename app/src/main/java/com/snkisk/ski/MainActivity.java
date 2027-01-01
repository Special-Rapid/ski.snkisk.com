package com.snkisk.ski;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.Manifest;
import android.content.pm.PackageManager;
import android.provider.Settings;
import java.util.function.Consumer;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.lang.ref.WeakReference;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.ExecutorService;

public final class MainActivity extends Activity {
    private static final ExecutorService IO = SessionHistory.io;
    private static final StandardExport EXPORT = RecordingService.control.getStandardExport();
    private final Map<String, Button> exportButtons = new LinkedHashMap<>();
    private final Runnable exportObserver = this::renderExport;
    private final Map<Integer,TextView> rows = new LinkedHashMap<>();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final RecordingControl control = RecordingService.control;
    private final Consumer<RecordingState> observer = this::render;
    private LinearLayout page, history;
    private Button action, settings, pause;
    private Switch screenOff;
    private TravelOption travel;
    private TextView title, message, hint, historyTitle, sensorTitle;
    private Button profileButton, sensorCheck, marker, practice;
    private RecordingHeader recordingHeader;
    private TextView markerInfo, height, ambientStatus, sensorNotice;
    private AmbientSelection ambient = new AmbientSelection(), restoredAmbient;
    private SensorTrialDialog trial;
    private DataGuide guide;
    private Button guideButton;
    private int guideSection = -1;
    private boolean resumed;
    private boolean recheckRequired;
    private DeviceMonitor monitor;
    private ProfileEditor editor;
    private CaptureProfile profile = new CaptureProfile();
    private CaptureProfile waitingForGrant, startAfterGrant, restoredDraft;
    private Bundle restoredPreset;
    private boolean notificationDenied;
    private int historyEpoch;
    private StandardExport.Request picker;
    private android.app.AlertDialog exportChoice;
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

    private Button configureButton(Button b, String text, View.OnClickListener listener) {
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(16);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(TEAL);
        b.setOnClickListener(listener);
        return b;
    }

    private Button button(LinearLayout parent, String text, View.OnClickListener listener) {
        Button b = configureButton(new Button(this), text, listener);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(10);
        parent.addView(b, params);
        return b;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (saved != null) {
            String source = saved.getString("selected");
            if (source != null) picker = EXPORT.restore(saved.getInt("exportCode", 1),
                    source, saved.getBoolean("includeTravel"));
            CaptureProfile restored = CaptureProfile.decode(saved.getString("profile"));
            if (restored != null) profile = restored;
            waitingForGrant = CaptureProfile.decode(saved.getString("pendingProfile"));
            restoredDraft = CaptureProfile.decode(saved.getString("draftProfile"));
            if (restoredDraft != null) restoredPreset = saved.getBundle("draftPreset");
        }
        if (getLastNonConfigurationInstance() instanceof AmbientSelection[] choices) {
            ambient = choices[0];
            restoredAmbient = choices[1];
        }
        editor = new ProfileEditor(this);
        page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(24), dp(24), dp(24), dp(32));
        setContentView(ScreenLayout.scroll(getWindow(), page));
        label("SKI MOTION    /    室内テスト", 15, TEAL).setLetterSpacing(.08f);
        title = label("計測の準備", 32, INK);
        title.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        label("安全な場所で停止してから操作してください。", 15, INK);
        profileButton = button(page, "", v -> editProfile(profile));
        profileButton.setBackgroundColor(0xffd9eeec);
        profileButton.setTextColor(TEAL);
        profileButton.setSingleLine(false);
        profileButton.setMinHeight(dp(52));
        recordingHeader = new RecordingHeader(title, profileButton);
        profileButton.addOnLayoutChangeListener((v, l, t, r, b, oldL, oldT, oldR, oldB) -> {
            if (r - l != oldR - oldL) showProfile(control.getState());
        });
        sensorNotice = label("", 15, RED);
        sensorNotice.setVisibility(View.GONE);
        sensorNotice.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        screenOff = new Switch(this);
        screenOff.setText("画面を消しても記録");
        screenOff.setTextSize(17);
        screenOff.setTextColor(INK);
        screenOff.setMinHeight(dp(48));
        screenOff.setChecked(saved == null || saved.getBoolean("screenOff", true));
        notificationDenied = saved != null && saved.getBoolean("denied");
        page.addView(screenOff);
        hint = label("", 14, INK);
        screenOff.setOnCheckedChangeListener((button, enabled) -> showMode());
        travel = new TravelOption(this);
        page.addView(travel.getView());
        RecordingActions controls = new RecordingActions(this);
        pause = configureButton(controls.getPause(), getString(R.string.pause_recording), v -> {
            RecordingState state = control.getState();
            if (state.getPhase() == Phase.PAUSED) control.resume(state.getId());
            else control.pause(state.getId());
        });
        action = configureButton(controls.getAction(), "記録を開始", v -> {
            RecordingState state = control.getState();
            if (state.getActive()) control.stop(state.getId(), StopSource.APP);
            else requestStart();
        });
        page.addView(controls);
        message = label("この端末内に保存します", 14, TEAL);
        message.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        marker = button(page, getString(R.string.mark_now), v -> {
            String id = (String) v.getTag();
            if (id != null) control.mark(id, SystemClock.elapsedRealtimeNanos());
        });
        marker.setBackgroundColor(0xffd9eeec);
        marker.setTextColor(TEAL);
        marker.setMinHeight(dp(48));
        markerInfo = label("", 14, INK);
        markerInfo.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        height = label("", 15, INK);
        height.setVisibility(View.GONE);
        ambientStatus = label("", 15, INK);
        ambientStatus.setVisibility(View.GONE);
        editor.addResumeOptions(page, control);
        settings = button(page, "通知設定を開く", v -> startActivity(
                new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName())));
        practice = button(page, getString(R.string.rhythm_entry), v -> {
            if (resumed && control.getState().getCanBegin() && waitingForGrant == null
                    && startAfterGrant == null && !travel.getAwaitingDecision())
                startActivity(new Intent(this, PracticeActivity.class));
        });
        practice.setBackgroundColor(0xffd9eeec);
        practice.setTextColor(TEAL);
        practice.setMinHeight(dp(48));
        monitor = new DeviceMonitor(label("端末の状態を確認中", 14, INK),
                label("", 14, INK), INK, RED);
        trial = new SensorTrialDialog(this, () -> resumed && !isFinishing() && !isDestroyed()
                && !control.getState().getActive() && waitingForGrant == null && startAfterGrant == null
                && !travel.getAwaitingDecision());
        sensorCheck = button(page, getString(R.string.trial_entry), v -> trial.show(profile));
        sensorCheck.setBackgroundColor(0xffd9eeec);
        sensorCheck.setTextColor(TEAL);
        sensorCheck.setMinHeight(dp(48));
        guide = new DataGuide(this);
        if (saved != null) guideSection = saved.getInt("dataGuide", -1);
        guideButton = button(page, getString(R.string.data_entry), v -> showGuide(0));
        guideButton.setBackgroundColor(0xffd9eeec);
        guideButton.setTextColor(TEAL);
        guideButton.setMinHeight(dp(48));
        guideButton.setSingleLine(false);
        sensorTitle = label("モーションセンサー", 20, INK);
        for (MotionSensors motion : MotionSensors.values()) {
            LinearLayout row = new LinearLayout(this);
            row.setPadding(0, dp(5), 0, dp(5));
            page.addView(row);
            TextView name = new TextView(this);
            name.setText(motion.getLabel());
            name.setTextSize(16);
            name.setTextColor(INK);
            row.addView(name, new LinearLayout.LayoutParams(0, -2, 1));
            TextView value = new TextView(this);
            value.setTextColor(INK);
            value.setTextSize(16);
            value.setGravity(Gravity.END);
            value.setMaxWidth(dp(Math.max(120, (getResources().getConfiguration().screenWidthDp - 48) * 3 / 5)));
            value.setTag("確認中");
            row.addView(value);
            rows.put(motion.getType(), value);
        }
        historyTitle = label(getString(R.string.history_title), 20, INK);
        historyTitle.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        history = new LinearLayout(this);
        history.setOrientation(LinearLayout.VERTICAL);
        page.addView(history);
    }

    @Override protected void onStart() {
        super.onStart();
        EXPORT.observe(exportObserver);
        control.observe(observer);
        monitor.start();
    }

    @Override protected void onStop() {
        EXPORT.remove(exportObserver);
        monitor.stop();
        control.remove(observer);
        if (waitingForGrant == null && startAfterGrant == null) travel.leave();
        RecordingState state = control.getState();
        if (state.getActive() && !state.getScreenOff() && !isChangingConfigurations())
            control.stop(state.getId(), "interrupted");
        super.onStop();
    }

    @Override protected void onPause() {
        resumed = false;
        trial.interrupt();
        super.onPause();
    }

    @Override protected void onPostResume() {
        super.onPostResume();
        resumed = true;
        if (RecordingService.notificationsEnabled(this)) notificationDenied = false;
        showMode();
        updateAction(control.getState());
        if (startAfterGrant != null) {
            CaptureProfile requested = startAfterGrant;
            startAfterGrant = null;
            if (screenOff.isChecked() && RecordingService.notificationsEnabled(this)
                    && editor.startNotice(requested) == 0)
                RecordingService.start(this, true, requested, travel.consume(), takeAmbient());
        } else if (restoredDraft != null) {
            CaptureProfile draft = restoredDraft;
            restoredDraft = null;
            editProfile(draft);
        } else if (guideSection >= 0) {
            int section = guideSection;
            guideSection = -1;
            showGuide(section);
        }
    }

    // A configuration change can preserve this choice, but a saved preset or process restart cannot.
    @Override public Object onRetainNonConfigurationInstance() {
        return new AmbientSelection[] {ambient, editor.ambientDraft()};
    }

    private void showGuide(int section) {
        if (resumed && !isFinishing() && !isDestroyed() && !control.getState().getActive()
                && waitingForGrant == null && startAfterGrant == null && !travel.getAwaitingDecision()) {
            guide.show(section);
        }
    }

    private AmbientSelection takeAmbient() {
        AmbientSelection choice = ambient;
        ambient = new AmbientSelection();
        return choice;
    }

    private void showProfile(RecordingState state) {
        AmbientSelection choice = state.getActive() ? state.getAmbient() : ambient;
        String extra = choice.getSummary();
        recordingHeader.show(editor, profile, state, extra);
    }

    private void editProfile(CaptureProfile draft) {
        Bundle preset = restoredPreset;
        restoredPreset = null;
        if (control.getState().getActive() || waitingForGrant != null || startAfterGrant != null) return;
        AmbientSelection selection = restoredAmbient == null ? ambient : restoredAmbient;
        restoredAmbient = null;
        editor.show(draft, preset, selection, (applied, extras) -> {
            if (control.getState().getActive() || waitingForGrant != null || startAfterGrant != null) return false;
            profile = applied;
            ambient = extras;
            showProfile(control.getState());
            updateAction(control.getState());
            return true;
        });
    }

    @Override protected void onDestroy() {
        trial.dismiss();
        editor.dismiss();
        travel.dismiss();
        if (exportChoice != null) exportChoice.dismiss();
        guide.dismiss();
        if (isFinishing() && picker != null) EXPORT.cancel(picker);
        super.onDestroy();
    }

    private void showMode() {
        if (!screenOff.isChecked()) hint.setText("画面を離れると終了します。最長2時間です。");
        else if (Build.VERSION.SDK_INT >= 34) hint.setText("通知を消すと記録も終了します。最長2時間です。");
        else hint.setText("通知からも終了できます。最長2時間で自動終了します。");
        settings.setVisibility(notificationDenied && !control.getState().getActive() ? View.VISIBLE : View.GONE);
    }

    private void showSelectedSensors() {
        for (MotionSensors sensor : MotionSensors.values()) {
            TextView row = rows.get(sensor.getType());
            boolean wanted = profile.getSelection().includes(sensor);
            row.setText(wanted ? (String) row.getTag() : "未選択");
            row.setTextColor(INK);
        }
    }

    private void updateAction(RecordingState state) {
        boolean active = state.getActive();
        MotionInventory inventory = active ? null : editor.inventory();
        monitor.preview(active ? null : profile, ambient, inventory);
        if (!active) {
            for (MotionSensors sensor : MotionSensors.values())
                rows.get(sensor.getType()).setTag(inventory.label(sensor));
            if (state.getProgress().getStreams().isEmpty()) showSelectedSensors();
        }
        int notice = active ? 0 : inventory.notice(profile);
        recheckRequired = notice == R.string.sensors_unconfirmed;
        if (notice != 0) sensorNotice.setText(notice);
        sensorNotice.setVisibility(notice == 0 ? View.GONE : View.VISIBLE);
        action.setText(active ? getString(R.string.finish_recording)
                : recheckRequired ? getString(R.string.sensors_retry) : "記録を開始");
        boolean canAct = notice == 0 || recheckRequired;
        action.setBackgroundColor(active ? RED : canAct ? TEAL : 0xff546b78);
        action.setEnabled(canAct && !state.getFilesBusy() && state.getPracticeId() == null
                && state.getPhase() != Phase.STARTING && state.getPhase() != Phase.STOPPING);
    }

    private void requestStart() {
        boolean retry = recheckRequired;
        updateAction(control.getState());
        // A successful retry only restores the start button, even if access just returned.
        if (retry || recheckRequired || !action.isEnabled()) return;
        if (screenOff.isChecked() && !RecordingService.notificationsEnabled(this)) {
            if (Build.VERSION.SDK_INT >= 33 && !notificationDenied &&
                    checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                waitingForGrant = profile;
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 2);
            } else showDenied();
            return;
        }
        RecordingService.start(this, screenOff.isChecked(), profile, travel.consume(), takeAmbient());
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request == TravelOption.REQUEST) {
            travel.permissionResult();
            return;
        }
        if (request != 2) return;
        CaptureProfile pending = waitingForGrant;
        waitingForGrant = null;
        if (pending == null) return;
        if (results.length == 1 && results[0] == PackageManager.PERMISSION_GRANTED &&
                RecordingService.notificationsEnabled(this)) {
            startAfterGrant = pending;
        } else showDenied();
    }

    private void showDenied() {
        notificationDenied = true;
        travel.leave();
        screenOff.setChecked(false);
        showMode();
        message.setTextColor(RED);
        message.setText("通知がオフです。画面表示中のみ記録できます。");
    }

    private String elapsed(long seconds) {
        return String.format(Locale.ROOT, "%02d:%02d:%02d",
                seconds / 3600, seconds / 60 % 60, seconds % 60);
    }

    private void showMarkers(RecordingState state) {
        boolean recording = state.getPhase() == Phase.RECORDING;
        MarkerState marks = state.getMarkers();
        marker.setVisibility(recording ? View.VISIBLE : View.GONE);
        marker.setTag(recording ? state.getId() : null);
        marker.setEnabled(recording && marks.getAvailable());
        boolean visible = recording || marks.getCount() > 0 || marks.getFailed() || marks.getPending() != null;
        markerInfo.setVisibility(visible ? View.VISIBLE : View.GONE);
        if (!visible) return;
        String copy = marks.getCount() == 0 ? "" : getString(R.string.mark_saved, marks.getCount(),
                String.format(Locale.ROOT, "%.3f", marks.getLastNs() / 1e9));
        int detail = marks.getPending() != null ? R.string.mark_pending :
                marks.getFailed() ? R.string.mark_failed : !marks.getAvailable() ? R.string.mark_limit :
                marks.getCount() == 0 ? R.string.mark_info : 0;
        if (detail != 0) copy += (copy.isEmpty() ? "" : "\n") + getString(detail);
        markerInfo.setTextColor(marks.getFailed() ? RED : INK);
        if (!copy.contentEquals(markerInfo.getText())) markerInfo.setText(copy);
    }

    private void showHeight(boolean recording, Progress progress) {
        boolean visible = recording && progress.getEstimatingHeight();
        height.setVisibility(visible ? View.VISIBLE : View.GONE);
        if (!visible) return;
        HeightChange change = progress.getHeightChange();
        String line = getString(R.string.pressure_waiting);
        if (change != null) {
            int meters = change.getRoundedMeters();
            line = getString(R.string.pressure_change, meters > 0 ? "+" + meters : Integer.toString(meters),
                    elapsed(change.getReferenceNs() / 1_000_000_000L),
                    elapsed(change.getMeasuredNs() / 1_000_000_000L));
        }
        if (!line.contentEquals(height.getText())) height.setText(line);
    }

    private void render(RecordingState state) {
        showMarkers(state);
        travel.render(state);
        Progress progress = state.getProgress();
        boolean active = state.getActive();
        boolean recording = state.getPhase() == Phase.RECORDING;
        showHeight(recording, progress);
        String ambientText = progress.getAmbientStatus();
        ambientStatus.setVisibility(ambientText == null ? View.GONE : View.VISIBLE);
        if (ambientText != null) ambientStatus.setText(active ? ambientText : "前回の記録\n" + ambientText);
        boolean paused = state.getPhase() == Phase.PAUSED;
        pause.setVisibility(active ? View.VISIBLE : View.GONE);
        pause.setText(paused || state.getPhase() == Phase.RESUMING
                ? R.string.resume_recording : R.string.pause_recording);
        pause.setEnabled(recording || paused);
        sensorCheck.setVisibility(active ? View.GONE : View.VISIBLE);
        guideButton.setVisibility(active ? View.GONE : View.VISIBLE);
        if (active) guide.dismiss();
        practice.setVisibility(state.getCanBegin() ? View.VISIBLE : View.GONE);
        if (active) {
            trial.dismiss();
            profile = state.getProfile();
            ambient = new AmbientSelection();
            restoredAmbient = null;
            editor.dismiss();
        }
        profileButton.setEnabled(!active);
        editor.showResumeOptions(state);
        showProfile(state);
        screenOff.setEnabled(!active);
        if (active) screenOff.setChecked(state.getScreenOff());
        showMode();
        updateAction(state);
        historyTitle.setVisibility(active || state.getFilesBusy() ? View.GONE : View.VISIBLE);
        history.setVisibility(active || state.getFilesBusy() ? View.GONE : View.VISIBLE);
        String heading = progress.getTotalSamples() == 0 ? "モーションセンサー"
                : active ? "全区間の受信件数と平均頻度" : "前回の受信件数と平均頻度";
        if (paused) heading = "開始から " + elapsed(progress.getSeconds());
        if (!heading.contentEquals(sensorTitle.getText())) sensorTitle.setText(heading);
        if (!progress.getStreams().isEmpty()) rows.forEach((type, row) -> {
            String text = progress.getStreams().getOrDefault(type, (String) row.getTag());
            row.setText(text);
            row.setTextColor(text.contains("なし") || text.contains("失敗") || text.contains("要確認") || text.contains("受信先行") ? RED : INK);
        });
        else if (active) showSelectedSensors();
        message.setTextColor(TEAL);
        switch (state.getPhase()) {
            case IDLE:
                title.setText("計測の準備");
                message.setText("この端末内に保存します");
                break;
            case STARTING:
                monitor.start();
                title.setText("準備中");
                message.setText("センサーを確認しています");
                break;
            case PAUSING:
                title.setText(R.string.recording_pausing);
                message.setText("受信済みのデータを保存しています");
                break;
            case PAUSED:
                title.setText(R.string.recording_paused);
                String note = progress.getResumableGps()
                        ? "再開するとGPSも使います。休止中も2時間の上限に含まれます。"
                        : "休止中も2時間の上限に含まれます。";
                if (!note.contentEquals(message.getText())) message.setText(note);
                break;
            case RESUMING:
                monitor.start();
                title.setText("再開中");
                message.setText("センサーを確認しています");
                break;
            case RECORDING:
                title.setText(elapsed(progress.getSeconds()));
                String status = progress.liveMessage(false, this::getString);
                if (!status.contentEquals(message.getText())) message.setText(status);
                message.setTextColor(progress.getNeedsLiveReview() ? RED : TEAL);
                break;
            case STOPPING:
                title.setText("保存中");
                message.setText("受信済みのデータを書き込んでいます");
                break;
            case FINISHED:
                String reason = state.getReason();
                String result = resultLabel(reason);
                title.setText(result);
                if ("storage_start".equals(reason)) {
                    monitor.start();
                    message.setText(getString(R.string.storage_start, RecordingSpace.START_MIB));
                    message.setTextColor(RED);
                } else if ("low_storage".equals(reason)) {
                    monitor.start();
                    message.setText(getString(R.string.storage_stop, RecordingSpace.STOP_MIB));
                    message.setTextColor(RED);
                } else if ("start_failed".equals(reason)) {
                    message.setText("記録を開始できませんでした。通知設定を確認してください。");
                    message.setTextColor(RED);
                } else if ("error".equals(reason) || "overloaded".equals(reason)) {
                    message.setText("空き容量とセンサーを確認してください。履歴から保存分を取り出せます。");
                    message.setTextColor(RED);
                } else if (progress.getTotalSamples() == 0) {
                    message.setText("受信したデータはありません");
                    message.setTextColor(RED);
                } else if (progress.getNeedsTimingReview()) {
                    message.setText(progress.timingMessage(true));
                    message.setTextColor(RED);
                } else message.setText(R.string.export_available);
                break;
        }
        if (state.getSavingMotion()) message.setText(R.string.motion_writing);
        if (!active && !state.getFilesBusy()) refresh();
    }

    static String resultLabel(String reason) {
        return switch (reason) {
            case "stopped" -> "記録終了";
            case "interrupted" -> "記録中断";
            case "storage_start" -> "空き容量不足";
            case "low_storage" -> "容量不足で中断";
            case "time_limit" -> "2時間で終了";
            case "notifications_disabled" -> "通知オフで終了";
            case "overloaded" -> "書き込み遅延";
            case "start_failed" -> "開始失敗";
            default -> "記録エラー";
        };
    }

    private void refresh() {
        int epoch = ++historyEpoch;
        IO.execute(() -> {
            boolean cleaned = SessionRemoval.retryPending(getFilesDir(), getNoBackupFilesDir());
            java.util.List<SessionHistory.Entry> entries = SessionHistory.entries(getFilesDir(), getNoBackupFilesDir());
            ui.post(() -> {
                if (isDestroyed() || epoch != historyEpoch || control.getState().getActive()) return;
                exportButtons.clear();
                history.removeAllViews();
                if (!cleaned) {
                    TextView pending = new TextView(this);
                    pending.setText("削除を完了できない記録があります。履歴を開いたときに再試行します。");
                    pending.setTextColor(RED);
                    history.addView(pending);
                }
                if (entries.isEmpty() && cleaned) {
                    TextView empty = new TextView(this);
                    empty.setText("保存した記録はありません");
                    empty.setTextColor(INK);
                    history.addView(empty);
                }
                entries.forEach(this::historyRow);
                renderExport();
            });
        });
    }

    private void pair(Button first, Button second) {
        LinearLayout.LayoutParams left = new LinearLayout.LayoutParams(0, -2, 1);
        left.topMargin = dp(10);
        left.setMarginEnd(dp(10));
        first.setLayoutParams(left);
        LinearLayout.LayoutParams right = new LinearLayout.LayoutParams(0, -2, 1);
        right.topMargin = dp(10);
        second.setLayoutParams(right);
    }

    private void historyRow(SessionHistory.Entry entry) {
        SavedSession session = entry.getSession();
        String name = session.getDir().getName();
        String reason = session.getDisplayReason();
        String stamp = android.text.format.DateFormat.format("MM/dd HH:mm:ss", session.getStartMs()).toString();
        String state = reason.isEmpty() ? "未完了" : resultLabel(reason);
        String duration = session.getDurationNs() > 0
                ? String.format(Locale.ROOT, "　%.1f 秒", session.getDurationNs() / 1e9) : "";
        if (entry.getTitle() != null) {
            TextView heading = new TextView(this);
            heading.setText(entry.getTitle());
            heading.setTextSize(17);
            heading.setTextColor(INK);
            heading.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
            heading.setPadding(0, dp(18), 0, dp(2));
            history.addView(heading);
        }
        TextView summary = new TextView(this);
        int format = entry.getHasConditions() ? R.string.session_conditions : R.string.session_summary;
        summary.setText(getString(format, stamp, state, duration));
        summary.setTextColor(INK);
        summary.setTextSize(16);
        summary.setPadding(0, entry.getTitle() == null ? dp(18) : 0, 0, 0);
        history.addView(summary);
        boolean stack = stackHistoryActions();
        LinearLayout details = new LinearLayout(this);
        details.setOrientation(stack ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        history.addView(details);
        Button quality = button(details, "記録品質を見る", v -> {
            if (!control.getState().getActive())
                startActivity(new Intent(this, QualityActivity.class).putExtra("session", name));
        });
        quality.setContentDescription(stamp + "　記録品質を見る");
        quality.setTextColor(TEAL);
        quality.setBackgroundColor(0xffd9eeec);

        if (session.getEditable()) {
            String label = entry.getUnreadable() ? "メモ読込不可" : "メモ・滑走条件";
            Button note = button(details, label, v -> {
                if (!control.getState().getActive())
                    startActivity(new Intent(this, NoteActivity.class).putExtra("session", name));
            });
            note.setContentDescription(stamp + "　" + label);
            note.setTextColor(entry.getUnreadable() ? RED : TEAL);
            note.setBackgroundColor(0xffd9eeec);
            note.setEnabled(!entry.getUnreadable());
            if (!stack) pair(quality, note);
        }

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(stack ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        history.addView(actions);
        Button edit = null;
        if (session.getEditable()) {
            edit = button(actions, "区間を編集", v -> {
                if (!control.getState().getActive())
                    startActivity(new Intent(this, IntervalActivity.class).putExtra("session", name));
            });
            edit.setContentDescription(stamp + "　区間を編集");
            edit.setBackgroundColor(0xffd9eeec);
            edit.setTextColor(TEAL);
        }
        Button export = button(actions, getString(R.string.export_action), v -> {
            if (EXPORT.getCurrent() != null || control.getState().getActive()) return;
            if (exportChoice != null && exportChoice.isShowing()) return;
            String record = stamp + "\n" + state + duration;
            exportChoice = StandardExportDialog.show(this, session, record, gps -> chooseDestination(name, gps));
        });
        export.setTag(stamp);
        exportButtons.put(name, export);
        if (!stack && edit != null) pair(edit, export);
    }

    private boolean stackHistoryActions() {
        return getResources().getConfiguration().fontScale > 1.3f ||
                getResources().getConfiguration().screenWidthDp < 360;
    }

    // History reads share the writer's queue. Update the visible rows without waiting for a refresh.
    private void renderExport() {
        StandardExport.Request request = EXPORT.getCurrent();
        boolean busy = request != null;
        if (busy && exportChoice != null) exportChoice.dismiss();
        int status = EXPORT.getWriting() ? R.string.export_busy : R.string.export_picking;
        String heading = getString(R.string.history_title);
        String separator = stackHistoryActions() ? "\n" : "　";
        historyTitle.setText(busy ? heading + separator + getString(status) : heading);
        exportButtons.forEach((name, button) -> {
            boolean target = busy && name.equals(request.getSource());
            button.setText(target ? status : R.string.export_action);
            button.setContentDescription(button.getTag() + "　" + button.getText());
            button.setEnabled(!busy);
            button.setBackgroundColor(busy ? 0xff546b78 : TEAL);
        });
    }

    private void chooseDestination(String name, boolean withTravel) {
        if (picker != null || control.getState().getActive()) return;
        picker = EXPORT.choose(name, withTravel);
        if (picker == null) return;
        try {
            startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT)
                    .addCategory(Intent.CATEGORY_OPENABLE).setType("application/zip")
                    .putExtra(Intent.EXTRA_TITLE, name + (withTravel ? "-gps.zip" : ".zip")), picker.getCode());
        } catch (RuntimeException unavailable) {
            EXPORT.cancel(picker);
            picker = null;
            reportExport(control.getState(), getString(R.string.export_unavailable), RED);
        }
    }

    @Override protected void onSaveInstanceState(Bundle out) {
        if (picker != null) {
            out.putString("selected", picker.getSource());
            out.putBoolean("includeTravel", picker.getIncludeTravel());
            out.putInt("exportCode", picker.getCode());
        }
        out.putString("profile", profile.encode());
        if (waitingForGrant != null) out.putString("pendingProfile", waitingForGrant.encode());
        CaptureProfile draft = editor.draft();
        if (draft != null) {
            out.putString("draftProfile", draft.encode());
            out.putBundle("draftPreset", editor.presetDraft());
        }
        out.putBoolean("screenOff", screenOff.isChecked());
        out.putBoolean("denied", notificationDenied);
        out.putInt("dataGuide", guide.section());
        super.onSaveInstanceState(out);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (picker == null || code != picker.getCode() || isDestroyed()) return;
        StandardExport.Request request = picker;
        picker = null;
        if (request != EXPORT.getCurrent() || EXPORT.getWriting()) return;
        if (result != RESULT_OK || data == null || data.getData() == null) {
            EXPORT.cancel(request);
            if (result == RESULT_OK) reportExport(control.getState(), getString(R.string.export_failed), RED);
            return;
        }
        Uri target = data.getData();
        Context context = getApplicationContext();
        WeakReference<MainActivity> owner = new WeakReference<>(this);
        RecordingState atExport = control.getState();
        if (!atExport.getActive() && !atExport.getFilesBusy()) message.setText(R.string.export_writing);
        EXPORT.write(request, ui::post, () -> {
            Path dir = context.getFilesDir().toPath().resolve(request.getSource());
            boolean writable = context.checkUriPermission(target, android.os.Process.myPid(),
                    android.os.Process.myUid(), Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
                    == PackageManager.PERMISSION_GRANTED;
            if (!ExportTarget.accepts(target.getScheme(), target.getAuthority(),
                    DocumentsContract.isDocumentUri(context, target), writable)) {
                throw new IOException("Expected a writable document");
            }
            // A recording may have been removed while the document picker was open.
            if (!Files.isDirectory(dir, LinkOption.NOFOLLOW_LINKS)) {
                throw new IOException("Recording no longer available");
            }
            try (OutputStream out = context.getContentResolver().openOutputStream(target, "wt")) {
                if (out == null) throw new IOException();
                MotionArchive.write(dir, out, request.getIncludeTravel());
            }
        }, saved -> {
            MainActivity activity = owner.get();
            String resultText = context.getString(saved ? R.string.export_saved : R.string.export_failed);
            if (activity == null) Toast.makeText(context, resultText, Toast.LENGTH_LONG).show();
            else activity.reportExport(atExport, resultText, saved ? TEAL : RED);
        });
    }

    private void reportExport(RecordingState atExport, String result, int color) {
        ui.post(() -> {
            // An earlier export can finish after a new recording starts.
            if (isDestroyed() || atExport != control.getState() || atExport.getActive()
                    || atExport.getFilesBusy() || EXPORT.getCurrent() != null) {
                Toast.makeText(getApplicationContext(), result, Toast.LENGTH_LONG).show();
                return;
            }
            message.setTextColor(color);
            message.setText(result);
            if (!message.getLocalVisibleRect(new android.graphics.Rect()))
                Toast.makeText(this, result, Toast.LENGTH_LONG).show();
        });
    }
}
