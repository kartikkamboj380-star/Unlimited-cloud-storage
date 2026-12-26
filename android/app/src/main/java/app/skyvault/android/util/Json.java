package app.skyvault.android.util;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * A tiny JSON reader and writer.
 *
 * The application deliberately has **no third party libraries**: the whole
 * APK is built from the Android framework and the JDK. That keeps the
 * download small, the memory footprint low and - the reason this class
 * exists - lets the whole transfer logic run on a plain JVM, where it is
 * tested against a real SkyVault backend.
 *
 * The parser understands the whole of RFC 8259: objects, arrays, strings
 * (with the escapes), numbers, booleans and null.
 */
public final class Json {

    private Json() {
    }

    // ------------------------------------------------------------------ read

    public static Object parse(String text) {
        if (text == null) {
            throw new JsonException("empty document");
        }
        Parser parser = new Parser(text);
        parser.skipWhitespace();
        Object value = parser.readValue();
        parser.skipWhitespace();
        if (!parser.atEnd()) {
            throw new JsonException("trailing characters at " + parser.position());
        }
        return value;
    }

    @SuppressWarnings("unchecked")
    public static Map<String, Object> parseObject(String text) {
        Object value = parse(text);
        if (!(value instanceof Map)) {
            throw new JsonException("the document is not an object");
        }
        return (Map<String, Object>) value;
    }

    /** A string at {@code key}, or {@code null}. */
    public static String optString(Map<String, Object> object, String key) {
        Object value = object == null ? null : object.get(key);
        if (value == null) {
            return null;
        }
        return value instanceof String ? (String) value : String.valueOf(value);
    }

    public static String string(Map<String, Object> object, String key, String fallback) {
        String value = optString(object, key);
        return value == null ? fallback : value;
    }

    public static long optLong(Map<String, Object> object, String key, long fallback) {
        Object value = object == null ? null : object.get(key);
        if (value instanceof Number) {
            return ((Number) value).longValue();
        }
        if (value instanceof String) {
            try {
                return Long.parseLong((String) value);
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        return fallback;
    }

    public static int optInt(Map<String, Object> object, String key, int fallback) {
        return (int) optLong(object, key, fallback);
    }

    public static boolean optBool(Map<String, Object> object, String key, boolean fallback) {
        Object value = object == null ? null : object.get(key);
        if (value instanceof Boolean) {
            return (Boolean) value;
        }
        if (value instanceof String) {
            return Boolean.parseBoolean((String) value);
        }
        return fallback;
    }

    @SuppressWarnings("unchecked")
    public static List<Object> optList(Map<String, Object> object, String key) {
        Object value = object == null ? null : object.get(key);
        if (value instanceof List) {
            return (List<Object>) value;
        }
        return new ArrayList<>();
    }

    @SuppressWarnings("unchecked")
    public static List<Map<String, Object>> optObjectList(Map<String, Object> object, String key) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object item : optList(object, key)) {
            if (item instanceof Map) {
                out.add((Map<String, Object>) item);
            }
        }
        return out;
    }

    // ----------------------------------------------------------------- write

    public static String write(Object value) {
        StringBuilder out = new StringBuilder();
        writeValue(out, value);
        return out.toString();
    }

    private static void writeValue(StringBuilder out, Object value) {
        if (value == null) {
            out.append("null");
        } else if (value instanceof Map) {
            out.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                writeString(out, String.valueOf(entry.getKey()));
                out.append(':');
                writeValue(out, entry.getValue());
            }
            out.append('}');
        } else if (value instanceof Iterable) {
            out.append('[');
            boolean first = true;
            for (Object item : (Iterable<?>) value) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                writeValue(out, item);
            }
            out.append(']');
        } else if (value instanceof Boolean) {
            out.append(value.toString());
        } else if (value instanceof Number) {
            double d = ((Number) value).doubleValue();
            if (d == Math.rint(d) && !Double.isInfinite(d) && Math.abs(d) < 1e15) {
                out.append((long) d);
            } else {
                out.append(d);
            }
        } else {
            writeString(out, String.valueOf(value));
        }
    }

    private static void writeString(StringBuilder out, String value) {
        out.append('"');
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            switch (c) {
                case '"':
                    out.append("\\\"");
                    break;
                case '\\':
                    out.append("\\\\");
                    break;
                case '\n':
                    out.append("\\n");
                    break;
                case '\r':
                    out.append("\\r");
                    break;
                case '\t':
                    out.append("\\t");
                    break;
                case '\b':
                    out.append("\\b");
                    break;
                case '\f':
                    out.append("\\f");
                    break;
                default:
                    if (c < 0x20) {
                        out.append(String.format("\\u%04x", (int) c));
                    } else {
                        out.append(c);
                    }
            }
        }
        out.append('"');
    }

    /** A new object for building a request body. */
    public static Map<String, Object> object() {
        return new LinkedHashMap<>();
    }

    /** The exception of a broken document. */
    public static class JsonException extends RuntimeException {
        public JsonException(String message) {
            super(message);
        }
    }

    // ---------------------------------------------------------------- parser

    private static final class Parser {
        private final String text;
        private int index;

        Parser(String text) {
            this.text = text;
        }

        int position() {
            return index;
        }

        boolean atEnd() {
            return index >= text.length();
        }

        void skipWhitespace() {
            while (index < text.length()) {
                char c = text.charAt(index);
                if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
                    index++;
                } else {
                    break;
                }
            }
        }

        Object readValue() {
            if (atEnd()) {
                throw new JsonException("unexpected end of the document");
            }
            char c = text.charAt(index);
            switch (c) {
                case '{':
                    return readObject();
                case '[':
                    return readArray();
                case '"':
                    return readString();
                case 't':
                    expect("true");
                    return Boolean.TRUE;
                case 'f':
                    expect("false");
                    return Boolean.FALSE;
                case 'n':
                    expect("null");
                    return null;
                default:
                    return readNumber();
            }
        }

        private void expect(String literal) {
            if (!text.startsWith(literal, index)) {
                throw new JsonException("expected '" + literal + "' at " + index);
            }
            index += literal.length();
        }

        private Map<String, Object> readObject() {
            Map<String, Object> out = new LinkedHashMap<>();
            index++; // {
            skipWhitespace();
            if (!atEnd() && text.charAt(index) == '}') {
                index++;
                return out;
            }
            while (true) {
                skipWhitespace();
                String key = readString();
                skipWhitespace();
                if (atEnd() || text.charAt(index) != ':') {
                    throw new JsonException("expected ':' at " + index);
                }
                index++;
                skipWhitespace();
                out.put(key, readValue());
                skipWhitespace();
                if (atEnd()) {
                    throw new JsonException("unexpected end of the object");
                }
                char c = text.charAt(index++);
                if (c == '}') {
                    return out;
                }
                if (c != ',') {
                    throw new JsonException("expected ',' at " + (index - 1));
                }
            }
        }

        private List<Object> readArray() {
            List<Object> out = new ArrayList<>();
            index++; // [
            skipWhitespace();
            if (!atEnd() && text.charAt(index) == ']') {
                index++;
                return out;
            }
            while (true) {
                skipWhitespace();
                out.add(readValue());
                skipWhitespace();
                if (atEnd()) {
                    throw new JsonException("unexpected end of the array");
                }
                char c = text.charAt(index++);
                if (c == ']') {
                    return out;
                }
                if (c != ',') {
                    throw new JsonException("expected ',' at " + (index - 1));
                }
            }
        }

        private String readString() {
            if (atEnd() || text.charAt(index) != '"') {
                throw new JsonException("expected a string at " + index);
            }
            index++;
            StringBuilder out = new StringBuilder();
            while (true) {
                if (atEnd()) {
                    throw new JsonException("unterminated string");
                }
                char c = text.charAt(index++);
                if (c == '"') {
                    return out.toString();
                }
                if (c != '\\') {
                    out.append(c);
                    continue;
                }
                if (atEnd()) {
                    throw new JsonException("unterminated escape");
                }
                char escaped = text.charAt(index++);
                switch (escaped) {
                    case '"':
                        out.append('"');
                        break;
                    case '\\':
                        out.append('\\');
                        break;
                    case '/':
                        out.append('/');
                        break;
                    case 'b':
                        out.append('\b');
                        break;
                    case 'f':
                        out.append('\f');
                        break;
                    case 'n':
                        out.append('\n');
                        break;
                    case 'r':
                        out.append('\r');
                        break;
                    case 't':
                        out.append('\t');
                        break;
                    case 'u':
                        if (index + 4 > text.length()) {
                            throw new JsonException("broken unicode escape");
                        }
                        out.append((char) Integer.parseInt(text.substring(index, index + 4), 16));
                        index += 4;
                        break;
                    default:
                        throw new JsonException("unknown escape '\\" + escaped + "'");
                }
            }
        }

        private Object readNumber() {
            int start = index;
            if (!atEnd() && (text.charAt(index) == '-' || text.charAt(index) == '+')) {
                index++;
            }
            boolean decimal = false;
            while (!atEnd()) {
                char c = text.charAt(index);
                if (c >= '0' && c <= '9') {
                    index++;
                } else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') {
                    decimal = true;
                    index++;
                } else {
                    break;
                }
            }
            String literal = text.substring(start, index);
            if (literal.isEmpty()) {
                throw new JsonException("expected a number at " + start);
            }
            try {
                if (decimal) {
                    return Double.parseDouble(literal);
                }
                return Long.parseLong(literal);
            } catch (NumberFormatException exc) {
                throw new JsonException("broken number '" + literal + "'");
            }
        }
    }
}
