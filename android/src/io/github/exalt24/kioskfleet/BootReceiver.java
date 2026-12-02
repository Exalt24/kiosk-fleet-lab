package io.github.exalt24.kioskfleet;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Best effort start after boot or after an update; the HOME role is what reliably brings the app up. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        try {
            Intent launch = new Intent(c, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            c.startActivity(launch);
        } catch (RuntimeException ignored) {
            // Android blocks background activity starts for apps that are not the home app; nothing to do.
        }
    }
}
