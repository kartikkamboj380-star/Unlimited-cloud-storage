package app.skyvault.android;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;

import app.skyvault.android.ui.DriveActivity;
import app.skyvault.android.ui.LoginActivity;

/**
 * The launcher of the app.
 *
 * It only decides where the user has to go: to the sign in when nobody is
 * signed in, to the drive otherwise. It shows nothing itself.
 */
public class MainActivity extends Activity {

    /** The address of the server - the test harness uses it. */
    public static final String EXTRA_SERVER = "server";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        App app = (App) getApplication();

        Intent started = getIntent();
        String server = started == null ? null : started.getStringExtra(EXTRA_SERVER);
        if (server != null && !server.trim().isEmpty() && !server.trim().equals(app.store().server())) {
            app.useServer(server.trim());
        }

        Intent next;
        if (app.signedIn()) {
            next = new Intent(this, DriveActivity.class);
        } else {
            next = new Intent(this, LoginActivity.class);
        }
        startActivity(next);
        finish();
    }
}
