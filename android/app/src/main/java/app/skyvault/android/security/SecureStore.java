package app.skyvault.android.security;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.security.KeyStore;
import java.util.Arrays;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * The place where the token of the account lives.
 *
 * The token is a bearer credential: whoever has it *is* the account. It is
 * therefore never written to the disk in clear text - it is encrypted with
 * a key that the **Android keystore** keeps (hardware backed where the
 * device has a secure element).
 *
 * If the keystore of the device is broken, the token stays in the memory
 * of the process: the app works, but the user has to sign in again after
 * the app was closed. That is the right trade-off - a token on the disk
 * in clear text would be readable by every app with the storage
 * permission.
 */
public class SecureStore {

    private static final String KEYSTORE = "AndroidKeyStore";
    private static final String KEY_ALIAS = "skyvault.token.v1";
    private static final String PREFS = "skyvault.secure";
    private static final String PREF_TOKEN = "token";
    private static final String PREF_SERVER = "server";
    private static final String PREF_WIFI_ONLY = "wifi_only";
    private static final int GCM_TAG_BITS = 128;

    private final SharedPreferences prefs;
    private String memoryToken;

    public SecureStore(Context context) {
        this.prefs = context.getApplicationContext()
                .getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    // ---------------------------------------------------------------- token

    /** The token of the account - {@code null} when nobody is signed in. */
    public String token() {
        if (memoryToken != null) {
            return memoryToken;
        }
        String encrypted = prefs.getString(PREF_TOKEN, null);
        if (encrypted == null) {
            return null;
        }
        try {
            byte[] raw = Base64.decode(encrypted, Base64.NO_WRAP);
            byte[] iv = Arrays.copyOfRange(raw, 0, 12);
            byte[] payload = Arrays.copyOfRange(raw, 12, raw.length);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(GCM_TAG_BITS, iv));
            memoryToken = new String(cipher.doFinal(payload), "UTF-8");
            return memoryToken;
        } catch (Exception exc) {
            // the keystore was invalidated (the screen lock was removed, ...)
            prefs.edit().remove(PREF_TOKEN).apply();
            return null;
        }
    }

    /** Remembers the token of the account (encrypted). */
    public void setToken(String token) {
        memoryToken = token;
        if (token == null || token.isEmpty()) {
            prefs.edit().remove(PREF_TOKEN).apply();
            return;
        }
        try {
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE, key());
            byte[] iv = cipher.getIV();
            byte[] payload = cipher.doFinal(token.getBytes("UTF-8"));
            byte[] raw = new byte[iv.length + payload.length];
            System.arraycopy(iv, 0, raw, 0, iv.length);
            System.arraycopy(payload, 0, raw, iv.length, payload.length);
            prefs.edit().putString(PREF_TOKEN, Base64.encodeToString(raw, Base64.NO_WRAP)).apply();
        } catch (Exception exc) {
            // no keystore: the token stays in the memory of the process
            prefs.edit().remove(PREF_TOKEN).apply();
        }
    }

    public void clearToken() {
        memoryToken = null;
        prefs.edit().remove(PREF_TOKEN).apply();
    }

    private SecretKey key() throws Exception {
        KeyStore keyStore = KeyStore.getInstance(KEYSTORE);
        keyStore.load(null);
        if (keyStore.containsAlias(KEY_ALIAS)) {
            return ((KeyStore.SecretKeyEntry) keyStore.getEntry(KEY_ALIAS, null)).getSecretKey();
        }
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE);
        generator.init(new KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build());
        return generator.generateKey();
    }

    // --------------------------------------------------------------- server

    /** The address of the SkyVault deployment. */
    public String server() {
        return prefs.getString(PREF_SERVER, "");
    }

    public void setServer(String server) {
        prefs.edit().putString(PREF_SERVER, server == null ? "" : server.trim()).apply();
    }

    /** True when the transfers should only run on an unmetered network. */
    public boolean wifiOnly() {
        return prefs.getBoolean(PREF_WIFI_ONLY, false);
    }

    public void setWifiOnly(boolean value) {
        prefs.edit().putBoolean(PREF_WIFI_ONLY, value).apply();
    }
}
