package app.skyvault.android;

import android.app.Application;

import app.skyvault.android.net.ApiClient;
import app.skyvault.android.net.SkyVaultApi;
import app.skyvault.android.security.SecureStore;

/**
 * The application object.
 *
 * It holds the three things that live longer than a screen: the encrypted
 * store, the HTTP client and the typed API.
 */
public class App extends Application {

    private SecureStore store;
    private ApiClient client;
    private SkyVaultApi api;

    @Override
    public void onCreate() {
        super.onCreate();
        store = new SecureStore(this);
        client = new ApiClient(store.server(), store.token());
        api = new SkyVaultApi(client);
    }

    public SecureStore store() {
        return store;
    }

    public ApiClient client() {
        return client;
    }

    public SkyVaultApi api() {
        return api;
    }

    /** Points the app at a deployment and forgets an old token. */
    public void useServer(String server) {
        store.setServer(server);
        store.clearToken();
        client = new ApiClient(server, null);
        api = new SkyVaultApi(client);
    }

    /** Signs the account in and remembers the token (encrypted). */
    public void signIn(String email, String password) throws java.io.IOException {
        String token = api.login(email, password);
        store.setToken(token);
        client.setToken(token);
    }

    /** Remembers a token that came from the server (encrypted). */
    public void useToken(String token) {
        store.setToken(token);
        client.setToken(token);
    }

    /** True when somebody is signed in. */
    public boolean signedIn() {
        return client.hasToken();
    }
}
