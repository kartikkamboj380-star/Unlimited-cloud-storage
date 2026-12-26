package app.skyvault.android.ui;

import android.app.Activity;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.TextView;

import app.skyvault.android.App;
import app.skyvault.android.R;

/**
 * The screen of the sign in.
 *
 * The app asks for three things: the address of the SkyVault deployment,
 * the e-mail of the account and the password. The password is used for
 * this one request and then thrown away - the token that comes back is
 * stored encrypted in the keystore of Android.
 */
public class LoginActivity extends Activity {

    private EditText server;
    private EditText email;
    private EditText password;
    private TextView error;
    private Button signIn;
    private Button register;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_login);

        server = findViewById(R.id.server);
        email = findViewById(R.id.email);
        password = findViewById(R.id.password);
        error = findViewById(R.id.error);
        signIn = findViewById(R.id.signIn);
        register = findViewById(R.id.register);

        App app = (App) getApplication();
        server.setText(app.store().server());

        signIn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                authenticate(false);
            }
        });
        register.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View view) {
                authenticate(true);
            }
        });
    }

    private void authenticate(boolean create) {
        String address = server.getText().toString().trim();
        String mail = email.getText().toString().trim();
        String secret = password.getText().toString();

        if (address.isEmpty()) {
            showError("Please enter the address of your SkyVault server.");
            return;
        }
        if (!address.startsWith("http://") && !address.startsWith("https://")) {
            address = "https://" + address;
            server.setText(address);
        }
        if (mail.isEmpty() || secret.isEmpty()) {
            showError("Please enter your e-mail and your password.");
            return;
        }
        if (create && secret.length() < 8) {
            showError("The password has to have at least 8 characters.");
            return;
        }

        App app = (App) getApplication();
        if (!address.equals(app.store().server())) {
            app.useServer(address);
        }

        hideError();
        setBusy(true);
        final String finalAddress = address;
        final String finalMail = mail;
        final String finalSecret = secret;

        Ui.work(new Ui.Work() {
            @Override
            public void run() throws Exception {
                if (create) {
                    String token = app.api().register(finalMail, finalSecret, finalMail.split("@")[0]);
                    app.useToken(token);
                } else {
                    app.signIn(finalMail, finalSecret);
                }
            }
        }, new Ui.Done() {
            @Override
            public void done(Exception failure, Object value) {
                setBusy(false);
                if (failure != null) {
                    showError(Ui.describe(failure));
                    return;
                }
                startActivity(new android.content.Intent(LoginActivity.this, DriveActivity.class));
                finish();
            }
        });
    }

    private void setBusy(boolean busy) {
        signIn.setEnabled(!busy);
        register.setEnabled(!busy);
        server.setEnabled(!busy);
        email.setEnabled(!busy);
        password.setEnabled(!busy);
    }

    private void showError(String message) {
        error.setText(message);
        error.setVisibility(View.VISIBLE);
    }

    private void hideError() {
        if (TextUtils.isEmpty(error.getText())) {
            error.setVisibility(View.GONE);
        } else {
            error.setVisibility(View.GONE);
        }
    }
}
