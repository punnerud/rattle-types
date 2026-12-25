// Prints the javac tree of each Java source file as one line of JSON. Parse only: nothing is attributed or run.
//
// stdin: one path per line. stdout: a header line, then one line per file:
//   {"file": path, "ok": bool, "errors": [..], "tree": NODE}
// A NODE is {"k": Tree.Kind name, "@": [line, column, last line], field: value, ..}. The fields are the getters of the kind's own
// interface (com.sun.source.tree), found by reflection and sorted by name, so a getter that a newer javac adds shows
// up as a new field. Values: a node, a list of nodes, a name or string, an enum name, a boolean, a set of modifiers, or
// a literal {"lit": type, "v": text}. Positions ("@") are not part of the tree and are left out of every comparison.
//
// Options: -source N (default: this javac's own), -nopos.
//
// AttrDump.java (same folder) reuses this writer after javac's attribution: it sets `hook`, which may add fields to a
// node. With no hook, as here, the output is the parse tree alone.
import com.sun.source.tree.*;
import com.sun.source.util.*;
import javax.lang.model.element.Modifier;
import javax.tools.*;
import java.io.*;
import java.lang.reflect.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

public class TreeDump {
    static final Set<String> SKIP = Set.of("getKind", "accept", "getLineMap", "getSourceFile", "getDocComments",
            "getClass", "hashCode", "toString", "getStartPosition", "getEndPosition", "getPreferredPosition");
    static final Map<Class<?>, List<Method>> GETTERS = new HashMap<>();
    static SourcePositions positions;
    static CompilationUnitTree unit;
    static LineMap lines;
    static boolean withPos = true;

    /** More fields for a node (AttrDump: types and symbols). before and after bracket the node and all below it. */
    interface Hook {
        void before(Tree t);
        void fields(StringBuilder sb, Tree t);
        void after(Tree t);
    }
    static Hook hook;

    public static void main(String[] args) throws Exception {
        String source = null;
        for (int i = 0; i < args.length; i++) {
            if (args[i].equals("-source")) source = args[++i];
            else if (args[i].equals("-nopos")) withPos = false;
        }
        JavaCompiler javac = ToolProvider.getSystemJavaCompiler();
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        out.println("{\"parser\": " + str("javac " + System.getProperty("java.version")) + ", \"source\": "
                + str(source == null ? "default (" + Runtime.version().feature() + ")" : source) + "}");
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        String path;
        while ((path = in.readLine()) != null) {
            if (path.isBlank()) continue;
            out.println(one(javac, path, source));
            out.flush();
        }
    }

    static String one(JavaCompiler javac, String path, String source) {
        StringBuilder sb = new StringBuilder();
        List<String> errors = new ArrayList<>();
        try {
            String text = Files.readString(Path.of(path), StandardCharsets.UTF_8);
            JavaFileObject file = new SimpleJavaFileObject(URI.create("string:///" + Path.of(path).getFileName()), JavaFileObject.Kind.SOURCE) {
                public CharSequence getCharContent(boolean ignore) { return text; }
            };
            DiagnosticListener<JavaFileObject> diags = d -> {
                if (d.getKind() == Diagnostic.Kind.ERROR) errors.add(d.getLineNumber() + ": " + d.getMessage(Locale.ROOT));
            };
            List<String> opts = new ArrayList<>(List.of("-proc:none"));
            if (source != null) { opts.add("--release"); opts.add(source); }
            JavacTask task = (JavacTask) javac.getTask(null, null, diags, opts, null, List.of(file));
            positions = Trees.instance(task).getSourcePositions();
            Iterator<? extends CompilationUnitTree> units = task.parse().iterator();
            unit = units.next();
            lines = unit.getLineMap();
            StringBuilder t = new StringBuilder();
            node(t, unit);
            sb.append("{\"file\": ").append(str(path)).append(", \"ok\": ").append(errors.isEmpty())
              .append(", \"errors\": ").append(strs(errors)).append(", \"tree\": ").append(t).append("}");
        } catch (Throwable e) {
            sb.setLength(0);
            sb.append("{\"file\": ").append(str(path)).append(", \"ok\": false, \"errors\": ")
              .append(strs(List.of("dumper: " + e))).append(", \"tree\": null}");
        }
        return sb.toString();
    }

    static List<Method> getters(Tree t) {
        Class<?> iface = t.getKind().asInterface();
        return GETTERS.computeIfAbsent(iface, c -> {
            Map<String, Method> found = new TreeMap<>();
            for (Method m : c.getMethods()) {
                if (m.getParameterCount() == 0 && !SKIP.contains(m.getName())
                        && !java.lang.reflect.Modifier.isStatic(m.getModifiers())
                        && (m.getName().startsWith("get") || m.getName().startsWith("is") || m.getName().startsWith("has")))
                    found.putIfAbsent(m.getName(), m);
            }
            return new ArrayList<>(found.values());
        });
    }

    static void node(StringBuilder sb, Tree t) {
        if (t == null) { sb.append("null"); return; }
        if (hook != null) hook.before(t);
        sb.append("{\"k\": ").append(str(t.getKind().name()));
        if (withPos) {
            long p = positions.getStartPosition(unit, t);
            if (p >= 0) sb.append(", \"@\": [").append(lines.getLineNumber(p)).append(", ").append(lines.getColumnNumber(p));
            long q = p >= 0 ? positions.getEndPosition(unit, t) : -1;
            if (p >= 0) sb.append(q >= 0 ? ", " + lines.getLineNumber(q) : "").append("]");
        }
        for (Method m : getters(t)) {
            Object v;
            try {
                v = m.invoke(t);
            } catch (InvocationTargetException e) {
                v = new Failed(String.valueOf(e.getCause()));
            } catch (Throwable e) {
                v = new Failed(String.valueOf(e));
            }
            String name = m.getName().replaceFirst("^(get|is|has)", "");
            name = Character.toLowerCase(name.charAt(0)) + name.substring(1);
            if (m.getName().startsWith("is")) name = "is" + Character.toUpperCase(name.charAt(0)) + name.substring(1);
            if (m.getName().startsWith("has")) name = "has" + Character.toUpperCase(name.charAt(0)) + name.substring(1);
            sb.append(", ").append(str(name)).append(": ");
            value(sb, v, t, m.getName());
        }
        if (t instanceof VariableTree || t instanceof MethodTree) internal(sb, t);
        if (hook != null) { hook.fields(sb, t); hook.after(t); }
        sb.append("}");
    }

    // What the public API does not show but the source says: an enum constant, a varargs parameter, a compact record
    // constructor, a record component, a local declared with `var`. Read from javac's own tree by reflection
    // (needs --add-exports jdk.compiler/com.sun.tools.javac.{tree,code}=ALL-UNNAMED); the field is "javac".
    static final String[] INTERNAL = {"ENUM", "VARARGS", "COMPACT_RECORD_CONSTRUCTOR", "RECORD"};
    static long[] bits;

    static void internal(StringBuilder sb, Tree t) {
        List<String> got = new ArrayList<>();
        try {
            if (bits == null) {
                Class<?> flags = Class.forName("com.sun.tools.javac.code.Flags");
                bits = new long[INTERNAL.length];
                for (int i = 0; i < INTERNAL.length; i++) bits[i] = flags.getField(INTERNAL[i]).getLong(null);
            }
            Object mods = t.getClass().getMethod("getModifiers").invoke(t);
            long f = mods.getClass().getField("flags").getLong(mods);
            for (int i = 0; i < INTERNAL.length; i++) if ((f & bits[i]) != 0) got.add(INTERNAL[i]);
            if (t instanceof VariableTree && (Boolean) t.getClass().getMethod("declaredUsingVar").invoke(t)) got.add("var");
        } catch (Throwable e) {
            got.add("failed: " + e);
        }
        sb.append(", \"javac\": ").append(strs(got));
    }

    record Failed(String why) {}

    static void value(StringBuilder sb, Object v, Tree owner, String getter) {
        if (v == null) sb.append("null");
        else if (v instanceof Failed f) sb.append("{\"failed\": ").append(str(f.why())).append("}");
        else if (v instanceof Tree t) node(sb, t);
        else if (v instanceof Boolean b) sb.append(b);
        else if (v instanceof javax.lang.model.element.Name n) sb.append(str(n.toString()));
        else if (v instanceof Enum<?> e) sb.append(str(e.name()));
        else if (owner instanceof LiteralTree && getter.equals("getValue")) literal(sb, v);
        else if (v instanceof Set<?> s) {
            List<String> names = new ArrayList<>();
            for (Object x : s) names.add(x.toString());
            Collections.sort(names);
            sb.append(strs(names));
        } else if (v instanceof Collection<?> c) {
            sb.append("[");
            boolean first = true;
            for (Object x : c) {
                if (!first) sb.append(", ");
                first = false;
                value(sb, x, owner, getter);
            }
            sb.append("]");
        } else if (v instanceof CharSequence s) sb.append(str(s.toString()));
        else sb.append("{\"other\": ").append(str(v.getClass().getSimpleName())).append("}");
    }

    static void literal(StringBuilder sb, Object v) {
        String type, text;
        if (v instanceof Integer i) { type = "int"; text = Integer.toString(i); }
        else if (v instanceof Long l) { type = "long"; text = Long.toString(l); }
        else if (v instanceof Float f) { type = "float"; text = Integer.toHexString(Float.floatToRawIntBits(f)); }
        else if (v instanceof Double d) { type = "double"; text = Long.toHexString(Double.doubleToRawLongBits(d)); }
        else if (v instanceof Character c) { type = "char"; text = Integer.toString(c); }
        else if (v instanceof Boolean b) { type = "boolean"; text = b.toString(); }
        else if (v instanceof String s) { type = "string"; text = s; }
        else { type = v.getClass().getSimpleName(); text = v.toString(); }
        sb.append("{\"lit\": ").append(str(type)).append(", \"v\": ").append(str(text)).append("}");
    }

    static String strs(List<String> xs) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < xs.size(); i++) sb.append(i > 0 ? ", " : "").append(str(xs.get(i)));
        return sb.append("]").toString();
    }

    static String str(String s) {
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '\t' -> sb.append("\\t");
                default -> {
                    if (c < 0x20 || c >= 0x7f) sb.append(String.format("\\u%04x", (int) c));
                    else sb.append(c);
                }
            }
        }
        return sb.append("\"").toString();
    }
}
