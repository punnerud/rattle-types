// One long-lived JVM that runs static methods of compiled snippets and prints what happened.
//
// stdin, one call per line:  Class <TAB> method <TAB> JSON array of arguments
// stdout, one line per call: ok <TAB> JSON value   |   err <TAB> exception class name   |   bad <TAB> why
// Arguments are converted to the method's own parameter types: int, long, short, byte, char, boolean, int[], long[],
// char[], boolean[], String. A method is found by its name alone, so each name must be unique in its class.
import java.io.*;
import java.lang.reflect.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

public class Runner {
    public static void main(String[] args) throws Exception {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), true, StandardCharsets.UTF_8);
        Map<String, Method> found = new HashMap<>();
        String line;
        while ((line = in.readLine()) != null) {
            String[] p = line.split("\t", 3);
            try {
                Method m = found.computeIfAbsent(p[0] + "." + p[1], k -> find(p[0], p[1]));
                Object[] a = convert(m.getParameterTypes(), new Json(p[2]).value());
                Object r;
                try {
                    r = m.invoke(null, a);
                } catch (InvocationTargetException e) {
                    out.println("err\t" + e.getCause().getClass().getName());
                    continue;
                }
                out.println("ok\t" + show(r));
            } catch (Throwable e) {
                out.println("bad\t" + e.toString().replace('\n', ' '));
            }
        }
    }

    static Method find(String cls, String name) {
        try {
            for (Method m : Class.forName(cls).getDeclaredMethods())
                if (m.getName().equals(name) && Modifier.isStatic(m.getModifiers())) { m.setAccessible(true); return m; }
        } catch (ClassNotFoundException e) {
            throw new RuntimeException(e);
        }
        throw new RuntimeException("no method " + cls + "." + name);
    }

    static Object[] convert(Class<?>[] types, Object json) {
        List<?> xs = (List<?>) json;
        Object[] out = new Object[types.length];
        for (int i = 0; i < types.length; i++) out[i] = one(types[i], xs.get(i));
        return out;
    }

    static Object one(Class<?> t, Object v) {
        if (v == null) return null;
        if (t == int.class || t == Integer.class) return ((Number) v).intValue();
        if (t == long.class || t == Long.class) return ((Number) v).longValue();
        if (t == short.class) return ((Number) v).shortValue();
        if (t == byte.class) return ((Number) v).byteValue();
        if (t == char.class) return (char) ((Number) v).intValue();
        if (t == boolean.class) return (Boolean) v;
        if (t == String.class) return (String) v;
        if (t.isArray()) {
            List<?> xs = (List<?>) v;
            Object a = Array.newInstance(t.getComponentType(), xs.size());
            for (int i = 0; i < xs.size(); i++) Array.set(a, i, one(t.getComponentType(), xs.get(i)));
            return a;
        }
        throw new RuntimeException("no conversion to " + t);
    }

    static String show(Object r) {
        if (r == null) return "null";
        if (r instanceof Character c) return Integer.toString(c);
        if (r instanceof Number || r instanceof Boolean) return r.toString();
        if (r instanceof String s) return '"' + s.replace("\\", "\\\\").replace("\"", "\\\"") + '"';
        if (r.getClass().isArray()) {
            StringBuilder sb = new StringBuilder("[");
            for (int i = 0; i < Array.getLength(r); i++) sb.append(i > 0 ? "," : "").append(show(Array.get(r, i)));
            return sb.append("]").toString();
        }
        return '"' + r.getClass().getName() + '"';
    }

    // A small JSON reader: arrays, integers, true, false, null, strings without escapes but \" and \\.
    static class Json {
        final String s;
        int i;
        Json(String s) { this.s = s; }
        Object value() {
            skip();
            char c = s.charAt(i);
            if (c == '[') {
                i++;
                List<Object> xs = new ArrayList<>();
                skip();
                if (s.charAt(i) == ']') { i++; return xs; }
                while (true) {
                    xs.add(value());
                    skip();
                    if (s.charAt(i) == ']') { i++; return xs; }
                }
            }
            if (c == '"') {
                StringBuilder sb = new StringBuilder();
                i++;
                while (s.charAt(i) != '"') {
                    if (s.charAt(i) == '\\') i++;
                    sb.append(s.charAt(i++));
                }
                i++;
                return sb.toString();
            }
            if (s.startsWith("true", i)) { i += 4; return true; }
            if (s.startsWith("false", i)) { i += 5; return false; }
            if (s.startsWith("null", i)) { i += 4; return null; }
            int j = i;
            while (j < s.length() && (Character.isDigit(s.charAt(j)) || s.charAt(j) == '-')) j++;
            String n = s.substring(i, j);
            i = j;
            return new java.math.BigInteger(n);
        }
        void skip() { while (i < s.length() && (s.charAt(i) == ' ' || s.charAt(i) == ',')) i++; }
    }
}
