package app.skyvault.android.ui;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.IOException;

/**
 * The small helpers of the screens.
 *
 * The app does not use a support library, so the dialogs are the ones of
 * the framework - they look exactly like the dialogs of the system on
 * every device.
 */
public final class Ui {

    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    private Ui() {
    }

    // ----------------------------------------------------------------- toasts

    public static void toast(Context context, String message) {
        if (context == null || message == null || message.isEmpty()) {
            return;
        }
        Toast.makeText(context, message, Toast.LENGTH_SHORT).show();
    }

    /** Shows the reason of a failure. */
    public static void error(Context context, Throwable error) {
        if (context == null) {
            return;
        }
        String message = describe(error);
        if (context instanceof Activity && ((Activity) context).isFinishing()) {
            return;
        }
        new AlertDialog.Builder(context)
                .setTitle("Something went wrong")
                .setMessage(message)
                .setPositiveButton(android.R.string.ok, null)
                .show();
    }

    /** The message of a failure, in the words of the user. */
    public static String describe(Throwable error) {
        if (error == null) {
            return "Something went wrong";
        }
        if (error instanceof app.skyvault.android.net.ApiClient.ApiException) {
            app.skyvault.android.net.ApiClient.ApiException api =
                    (app.skyvault.android.net.ApiClient.ApiException) error;
            String detail = api.detail();
            if (api.status() == 401) {
                return "The session has expired - please sign in again.";
            }
            if (api.status() == 404) {
                return "The server does not know this address. Check the server address.";
            }
            if (api.status() == 429) {
                return "Too many requests - please wait a moment.";
            }
            return detail == null || detail.isEmpty() ? ("The server answered " + api.status()) : detail;
        }
        if (error instanceof IOException) {
            String message = error.getMessage();
            return message == null || message.isEmpty() ? "The server could not be reached." : message;
        }
        String message = error.getMessage();
        return message == null || message.isEmpty() ? error.getClass().getSimpleName() : message;
    }

    // ---------------------------------------------------------------- threads

    /** A piece of work that runs away from the screen. */
    public interface Task {
        Object run() throws Exception;
    }

    /** A piece of work that does not answer with anything. */
    public interface Work {
        void run() throws Exception;
    }

    /** The answer of a piece of work. */
    public interface Done {
        void done(Exception error, Object result);
    }

    /**
     * Runs a piece of work in the background and calls back on the screen.
     */
    public static void run(Task task, Done done) {
        start(new ThreadBody() {
            @Override
            public Object body() throws Exception {
                return task.run();
            }
        }, done);
    }

    /**
     * Runs a piece of work in the background and calls back on the screen.
     */
    public static void work(Work work, Done done) {
        start(new ThreadBody() {
            @Override
            public Object body() throws Exception {
                work.run();
                return null;
            }
        }, done);
    }

    /** The body of a background thread. */
    private interface ThreadBody {
        Object body() throws Exception;
    }

    private static void start(final ThreadBody body, final Done done) {
        Thread thread = new Thread(new Runnable() {
            @Override
            public void run() {
                Exception failure = null;
                Object result = null;
                try {
                    result = body.body();
                } catch (Exception exc) {
                    failure = exc;
                }
                final Exception error = failure;
                final Object value = result;
                MAIN.post(new Runnable() {
                    @Override
                    public void run() {
                        if (done != null) {
                            done.done(error, value);
                        }
                    }
                });
            }
        }, "skyvault-task");
        thread.start();
    }

    // ---------------------------------------------------------------- loading

    /** The dialog that covers the screen while the app is working. */
    public static class Loading {
        private Dialog dialog;

        public void show(Activity activity, String message) {
            if (activity == null || activity.isFinishing()) {
                return;
            }
            hide();
            FrameLayout root = new FrameLayout(activity);
            LinearLayout card = new LinearLayout(activity);
            card.setOrientation(LinearLayout.VERTICAL);
            card.setPadding(48, 40, 48, 40);
            ProgressBar bar = new ProgressBar(activity);
            TextView label = new TextView(activity);
            label.setText(message == null ? "Please wait" : message);
            label.setGravity(Gravity.CENTER);
            label.setPadding(0, 24, 0, 0);
            card.addView(bar);
            card.addView(label);
            root.addView(card, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            dialog = new Dialog(activity);
            dialog.setContentView(root);
            dialog.setCancelable(false);
            try {
                dialog.show();
            } catch (RuntimeException ignored) {
                dialog = null;
            }
        }

        public void hide() {
            if (dialog != null) {
                try {
                    dialog.dismiss();
                } catch (RuntimeException ignored) {
                    // the window was already gone
                }
                dialog = null;
            }
        }
    }

    // --------------------------------------------------------------- dialogues

    /** Asks a yes or no question. */
    public static void confirm(Context context, String title, String message,
                               String yes, Runnable onYes) {
        new AlertDialog.Builder(context)
                .setTitle(title)
                .setMessage(message)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(yes, new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        onYes.run();
                    }
                })
                .show();
    }

    /** A dialog with a list of choices. */
    public static void choose(Context context, String title, String[] items, int[] icons,
                               OnChoice onChoice) {
        AlertDialog.Builder builder = new AlertDialog.Builder(context);
        builder.setTitle(title);
        builder.setItems(items, new android.content.DialogInterface.OnClickListener() {
            @Override
            public void onClick(android.content.DialogInterface dialog, int which) {
                onChoice.pick(which);
            }
        });
        builder.show();
    }

    /** The answer of a list of choices. */
    public interface OnChoice {
        void pick(int which);
    }

    /** Asks for a text. */
    public static void prompt(Context context, String title, String hint, String value,
                              OnText onText) {
        EditText input = new EditText(context);
        input.setHint(hint);
        input.setSingleLine(true);
        input.setText(value == null ? "" : value);
        input.setSelectAllOnFocus(true);
        int padding = (int) (20 * context.getResources().getDisplayMetrics().density);
        FrameLayout wrap = new FrameLayout(context);
        wrap.setPadding(padding, padding / 2, padding, 0);
        wrap.addView(input, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        new AlertDialog.Builder(context)
                .setTitle(title)
                .setView(wrap)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(android.R.string.ok, new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        onText.text(input.getText().toString());
                    }
                })
                .show();
    }

    /** The answer of a text question. */
    public interface OnText {
        void text(String value);
    }

    /** Asks for a number. */
    public static void promptNumber(Context context, String title, String hint, int value,
                                    OnNumber onNumber) {
        EditText input = new EditText(context);
        input.setHint(hint);
        input.setInputType(InputType.TYPE_CLASS_NUMBER);
        input.setText(String.valueOf(value));
        int padding = (int) (20 * context.getResources().getDisplayMetrics().density);
        FrameLayout wrap = new FrameLayout(context);
        wrap.setPadding(padding, padding / 2, padding, 0);
        wrap.addView(input, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        new AlertDialog.Builder(context)
                .setTitle(title)
                .setView(wrap)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(android.R.string.ok, new android.content.DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(android.content.DialogInterface dialog, int which) {
                        String text = input.getText().toString().trim();
                        int parsed = 0;
                        try {
                            parsed = text.isEmpty() ? 0 : Integer.parseInt(text);
                        } catch (NumberFormatException ignored) {
                            parsed = 0;
                        }
                        onNumber.number(parsed);
                    }
                })
                .show();
    }

    /** The answer of a number question. */
    public interface OnNumber {
        void number(int value);
    }

    /** Shows a message with one button. */
    public static void message(Context context, String title, String message) {
        new AlertDialog.Builder(context)
                .setTitle(title)
                .setMessage(message)
                .setPositiveButton(android.R.string.ok, null)
                .show();
    }

    /** A view that is only used to build a dialog. */
    public static View spacer(Context context) {
        View view = new View(context);
        view.setLayoutParams(new ViewGroup.LayoutParams(1, 1));
        return view;
    }
}
