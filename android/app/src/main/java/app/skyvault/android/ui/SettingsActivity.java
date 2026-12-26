package app.skyvault.android.ui;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ProgressBar;
import android.widget.TextView;

import app.skyvault.android.App;
import app.skyvault.android.R;
import app.skyvault.android.model.UserInfo;
import app.skyvault.android.net.SkyVaultApi;
import app.skyvault.android.util.Format;

/**
 * The settings of the app.
 *
 * The account, the used space, the address of the server and the switch
 * that keeps the transfers away from the mobile network.
 */
public class SettingsActivity extends Activity {

    private TextView accountName;
    private TextView accountEmail;
    private TextView usage;
    private ProgressBar usageBar;
    private EditText server;
    private CheckBox wifiOnly;
    private TextView directStatus;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_settings);

        accountName = findViewById(R.id.accountName);
        accountEmail = findViewById(R.id.accountEmail);
        usage = findViewById(R.id.usage);
        usageBar = findViewById(R.id.usageBar);
        server = findViewById(R.id.server);
        wifiOnly = findViewById(R.id.wifiOnly);
        directStatus = findViewById(R.id.directStatus);

        App app = (App) getApplication();
        server.setText(app.store().server());
        wifiOnly.setChecked(app.store().wifiOnly());

        wifiOnly.setOnCheckedChangeListener(new android.widget.CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(android.widget.CompoundButton button, boolean checked) {
                app.store().setWifiOnly(checked);
            }
        });
        findViewById(R.id.saveServer).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                saveServer();
            }
        });
        findViewById(R.id.signOut).setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                signOut();
            }
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        load();
    }

    private void load() {
        App app = (App) getApplication();
        Ui.run(new Ui.Task() {
            @Override
            public Object run() throws Exception {
                UserInfo user = app.api().me();
                SkyVaultApi.Usage numbers = app.api().usage();
                return new Object[]{user, numbers};
            }
        }, new Ui.Done() {
            @Override
            public void done(Exception failure, Object value) {
            if (failure != null) {
                Ui.error(SettingsActivity.this, failure);
                return;
            }
            Object[] answer = (Object[]) value;
            UserInfo user = (UserInfo) answer[0];
            SkyVaultApi.Usage numbers = (SkyVaultApi.Usage) answer[1];

            accountName.setText(user.name == null || user.name.isEmpty() ? user.email : user.name);
            accountEmail.setText(user.email);
            usage.setText("Used: " + Format.bytes(user.usedBytes)
                    + " · files: " + numbers.fileCount
                    + (user.maxUploadBytes != null
                    ? " · max. file: " + Format.bytes(user.maxUploadBytes) : ""));
            usageBar.setMax(100);
            if (user.maxUploadBytes != null && user.maxUploadBytes > 0) {
                usageBar.setProgress((int) Math.min(100, user.usedBytes * 100 / user.maxUploadBytes));
            } else {
                usageBar.setProgress(0);
            }
            loadDirect();
            }
        });
    }

    /** The state of the direct mode - the private channel of the account. */
    private void loadDirect() {
        App app = (App) getApplication();
        directStatus.setText(getString(R.string.direct_off));
        Ui.run(new Ui.Task() {
            @Override
            public Object run() throws Exception {
                return app.api().directChannel();
            }
        }, new Ui.Done() {
            @Override
            public void done(Exception failure, Object value) {
                if (failure != null || value == null) {
                    directStatus.setText(getString(R.string.direct_off));
                    return;
                }
                directStatus.setText(getString(R.string.direct_on));
            }
        });
    }

    private void saveServer() {
        String address = server.getText().toString().trim();
        if (address.isEmpty()) {
            Ui.toast(this, "The address of the server can not be empty");
            return;
        }
        if (!address.startsWith("http://") && !address.startsWith("https://")) {
            address = "https://" + address;
        }
        App app = (App) getApplication();
        if (address.equals(app.store().server())) {
            Ui.toast(this, "The address did not change");
            return;
        }
        app.useServer(address);
        Ui.toast(this, "The new address is saved - please sign in again");
        Intent intent = new Intent(this, LoginActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        startActivity(intent);
        finish();
    }

    private void signOut() {
        Ui.confirm(this, getString(R.string.sign_out),
                "The account will be removed from this phone.",
                getString(R.string.sign_out), new Runnable() {
                    @Override
                    public void run() {
                        App app = (App) getApplication();
                        app.store().clearToken();
                        app.client().setToken(null);
                        Intent intent = new Intent(SettingsActivity.this, LoginActivity.class);
                        intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
                        startActivity(intent);
                        finish();
                    }
                });
    }
}
