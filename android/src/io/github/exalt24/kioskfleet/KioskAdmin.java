package io.github.exalt24.kioskfleet;

import android.app.admin.DeviceAdminReceiver;
import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.provider.Settings;

/**
 * Kiosk policy. It only takes effect when this app is the device owner, which is set once when a tablet is
 * provisioned (adb shell dpm set-device-owner, or the QR code at the first set-up screen of a factory reset tablet).
 */
public class KioskAdmin extends DeviceAdminReceiver {
    static ComponentName component(Context c) { return new ComponentName(c, KioskAdmin.class); }

    static boolean isOwner(Context c) {
        DevicePolicyManager dpm = (DevicePolicyManager) c.getSystemService(Context.DEVICE_POLICY_SERVICE);
        return dpm.isDeviceOwnerApp(c.getPackageName());
    }

    /** Idempotent: safe to run on every start. Returns a short description of what is enforced. */
    static String apply(Context c) {
        if (!isOwner(c)) return "not device owner: immersive mode only";
        DevicePolicyManager dpm = (DevicePolicyManager) c.getSystemService(Context.DEVICE_POLICY_SERVICE);
        ComponentName admin = component(c);
        dpm.setLockTaskPackages(admin, new String[]{c.getPackageName()});
        dpm.setLockTaskFeatures(admin, DevicePolicyManager.LOCK_TASK_FEATURE_NONE); // no Home, no Recents, no notifications
        IntentFilter home = new IntentFilter(Intent.ACTION_MAIN);
        home.addCategory(Intent.CATEGORY_HOME);
        home.addCategory(Intent.CATEGORY_DEFAULT);
        dpm.addPersistentPreferredActivity(admin, home, new ComponentName(c, MainActivity.class));
        dpm.setKeyguardDisabled(admin, true);
        dpm.setStatusBarDisabled(admin, true);
        dpm.setGlobalSetting(admin, Settings.Global.STAY_ON_WHILE_PLUGGED_IN, "7");
        return "device owner: lock task, home pinned, keyguard and status bar off";
    }
}
