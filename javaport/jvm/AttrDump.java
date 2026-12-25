// The javac tree of each Java source file AFTER javac's own attribution (JavacTask.analyze), one line of JSON per file.
// The tree is written by TreeDump; this class adds, through TreeDump.hook, what javac decided:
//
//   "ty"    on an expression: its static type, erased. int, long, .., boolean, void, null, T[] or the binary name of a
//           class (java.util.Map$Entry). On a VARIABLE: the declared type (so `var` has one).
//   "cv"    on a name or member select that javac holds as a compile-time constant: the number as text (byte, short,
//           char, int, long) or true / false. Other constants (String, float, double) have none.
//   "sym"   on a name, a member select, a NEW_CLASS (its constructor), a METHOD, a VARIABLE and a class: what it is.
//             variable  {"k": field | enum_constant | local_variable | parameter | .., "owner": class, "static", "final"}
//             method    {"k": method | ctor, "owner": class, "name", "sig": "(int,java.lang.Object[])", "ret": type,
//                        "mods": [static, final, private, abstract, native, varargs, ..], "ofinal": the owner is a
//                        final class, "oiface": the owner is an interface}
//             class     {"k": class, "name", "final", "iface", "abstract", "inner": it holds an enclosing instance,
//                        "local": declared in a method or anonymous, "super": its superclass}
//           "via": "outer" on a bare name of an instance member whose receiver is an enclosing instance, not `this`.
//           "up": true on a static field of a superclass (not an interface) of the class that the code is in.
//   "call"  on a METHOD_INVOCATION: {"varargs": the arguments after the fixed ones are packed into an array,
//           "impl": {"owner", "abstract"} the method that the receiver's class runs, given only when the receiver's
//           static type is a final class (so no subclass can run another)}
//   "cls"   on a NEW_CLASS: the class that is made (the anonymous one if there is a body), as a class "sym";
//           "varargs" as for a call.
//   "gen"   true on a member, or a statement of a method body, that the source does not have: javac's default
//           constructor, the implicit super() call, a record's members.
//
// javac is the authority: nothing here checks or infers a type. A node that javac left without a type has no "ty".
//
// stdin: one path per line; all files are attributed together, in one task. stdout: a header line with the javac
// version and the options, then one line per file: {"file", "ok", "errors", "tree"}.
// Options: -patch module=dir (the files are sources of that module, as for java.base), -nopos, -release N.
// Needs --add-exports jdk.compiler/com.sun.tools.javac.{api,code,tree,util}=ALL-UNNAMED to compile and to run.
import com.sun.source.tree.*;
import com.sun.source.util.*;
import com.sun.tools.javac.api.BasicJavacTask;
import com.sun.tools.javac.code.Flags;
import com.sun.tools.javac.code.Symbol;
import com.sun.tools.javac.code.Symbol.*;
import com.sun.tools.javac.code.Type;
import com.sun.tools.javac.code.TypeTag;
import com.sun.tools.javac.code.Types;
import com.sun.tools.javac.tree.JCTree;
import com.sun.tools.javac.tree.JCTree.*;
import com.sun.tools.javac.tree.TreeInfo;
import javax.tools.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

public class AttrDump implements TreeDump.Hook {
    static Types types;
    final Set<JCTree> parsed = Collections.newSetFromMap(new IdentityHashMap<>());
    final ArrayDeque<JCClassDecl> classes = new ArrayDeque<>();

    public static void main(String[] args) throws Exception {
        List<String> opts = new ArrayList<>(List.of("-proc:none", "-XDshould-stop.ifError=FLOW", "-Xlint:none", "-nowarn"));
        for (int i = 0; i < args.length; i++) {
            if (args[i].equals("-patch")) { opts.add("--patch-module"); opts.add(args[++i]); }
            else if (args[i].equals("-release")) { opts.add("--release"); opts.add(args[++i]); }
            else if (args[i].equals("-nopos")) TreeDump.withPos = false;
        }
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        String version = "javac " + System.getProperty("java.version");
        out.println("{\"parser\": " + TreeDump.str(version) + ", \"source\": "
                + TreeDump.str("default (" + Runtime.version().feature() + ")") + ", \"attribution\": "
                + TreeDump.str(version + ", JavacTask.analyze") + ", \"options\": " + TreeDump.strs(opts) + "}");
        out.flush();
        List<String> paths = new ArrayList<>();
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        for (String p; (p = in.readLine()) != null; ) if (!p.isBlank()) paths.add(p);

        JavaCompiler javac = ToolProvider.getSystemJavaCompiler();
        StandardJavaFileManager fm = javac.getStandardFileManager(null, Locale.ROOT, StandardCharsets.UTF_8);
        Map<String, List<String>> errors = new HashMap<>();
        DiagnosticListener<JavaFileObject> diags = d -> {
            if (d.getKind() != Diagnostic.Kind.ERROR) return;
            String where = d.getSource() == null ? "" : Path.of(d.getSource().toUri()).toAbsolutePath().normalize().toString();
            errors.computeIfAbsent(where, k -> new ArrayList<>()).add(d.getLineNumber() + ": " + d.getMessage(Locale.ROOT));
        };
        JavacTask task = (JavacTask) javac.getTask(null, fm, diags, opts, null, fm.getJavaFileObjectsFromStrings(paths));
        AttrDump me = new AttrDump();
        Map<String, CompilationUnitTree> units = new HashMap<>();
        String failed = null;
        try {
            for (CompilationUnitTree u : task.parse()) {
                units.put(Path.of(u.getSourceFile().toUri()).toAbsolutePath().normalize().toString(), u);
                me.remember((JCTree) u);
            }
            task.analyze();
        } catch (Throwable e) {
            failed = "attribution: " + e;
        }
        types = Types.instance(((BasicJavacTask) task).getContext());
        TreeDump.positions = Trees.instance(task).getSourcePositions();
        TreeDump.hook = me;
        for (String path : paths) {
            String key = Path.of(path).toAbsolutePath().normalize().toString();
            CompilationUnitTree u = units.get(key);
            List<String> errs = new ArrayList<>(errors.getOrDefault(key, List.of()));
            if (failed != null) errs.add(failed);
            StringBuilder sb = new StringBuilder();
            String tree = "null";
            if (u != null) {
                try {
                    TreeDump.unit = u;
                    TreeDump.lines = u.getLineMap();
                    me.classes.clear();
                    StringBuilder t = new StringBuilder();
                    TreeDump.node(t, u);
                    tree = t.toString();
                } catch (Throwable e) {
                    errs.add("dumper: " + e);
                    tree = "null";
                }
            } else errs.add("dumper: no tree for this file");
            sb.append("{\"file\": ").append(TreeDump.str(path)).append(", \"ok\": ").append(errs.isEmpty())
              .append(", \"errors\": ").append(TreeDump.strs(errs)).append(", \"tree\": ").append(tree).append("}");
            out.println(sb);
            out.flush();
        }
        List<String> other = errors.getOrDefault("", List.of());
        if (!other.isEmpty()) System.err.println("errors with no file: " + other);
    }

    /** What the parser made: the members of classes and the statements of method bodies. Anything else found there
     *  after attribution was added by javac. */
    void remember(JCTree unit) {
        new com.sun.tools.javac.tree.TreeScanner() {
            @Override public void visitClassDef(JCClassDecl c) {
                parsed.add(c);
                for (JCTree d : c.defs) parsed.add(d);
                super.visitClassDef(c);
            }
            @Override public void visitMethodDef(JCMethodDecl m) {
                if (m.body != null) for (JCTree s : m.body.stats) parsed.add(s);
                super.visitMethodDef(m);
            }
        }.scan(unit);
    }

    final ArrayDeque<JCMethodDecl> methods = new ArrayDeque<>();

    @Override public void before(Tree t) {
        if (t instanceof JCClassDecl c) classes.push(c);
        if (t instanceof JCMethodDecl m) methods.push(m);
    }

    @Override public void after(Tree t) {
        if (t instanceof JCClassDecl) classes.pop();
        if (t instanceof JCMethodDecl) methods.pop();
    }

    @Override public void fields(StringBuilder sb, Tree tree) {
        JCTree t = (JCTree) tree;
        try {
            if (t instanceof JCClassDecl c) {
                if (c.sym != null) sb.append(", \"sym\": ").append(cls(c.sym));
            } else if (t instanceof JCMethodDecl m) {
                if (m.sym != null) sb.append(", \"sym\": ").append(sym(m.sym));
                if (!parsed.contains(m)) sb.append(", \"gen\": true");
            } else if (t instanceof JCVariableDecl v) {
                if (v.sym != null) {
                    ty(sb, v.sym.type);
                    sb.append(", \"sym\": ").append(sym(v.sym));
                    cv(sb, v.sym.type, v.sym.getConstValue());
                }
                if (!parsed.contains(v) && !classes.isEmpty() && classes.peek().defs.contains(v)) sb.append(", \"gen\": true");
            } else if (t instanceof JCStatement s) {
                JCMethodDecl m = methods.peek();
                if (!parsed.contains(s) && m != null && m.body != null && m.body.stats.contains(s)) sb.append(", \"gen\": true");
            }
            if (t instanceof JCExpression e && !(t instanceof JCPrimitiveTypeTree || t instanceof JCTypeApply
                    || t instanceof JCArrayTypeTree || t instanceof JCAnnotatedType || t instanceof JCWildcard
                    || t instanceof JCTypeUnion || t instanceof JCTypeIntersection || t instanceof JCAnnotation)) {
                ty(sb, e.type);
                if (t instanceof JCIdent || t instanceof JCFieldAccess) {
                    Symbol s = TreeInfo.symbol(t);
                    if (s != null) {
                        String js = sym(s);
                        if (js != null) {
                            if (t instanceof JCIdent && outer(s)) js = js.substring(0, js.length() - 1) + ", \"via\": \"outer\"}";
                            if (above(s)) js = js.substring(0, js.length() - 1) + ", \"up\": true}";
                            sb.append(", \"sym\": ").append(js);
                        }
                        if (s instanceof VarSymbol v && e.type != null) cv(sb, e.type, e.type.constValue());
                    }
                }
            }
            if (t instanceof JCMemberReference r && r.sym != null) sb.append(", \"sym\": ").append(sym(r.sym));
            if (t instanceof JCMethodInvocation c) {
                sb.append(", \"call\": {\"varargs\": ").append(c.varargsElement != null);
                Symbol s = TreeInfo.symbol(c.meth);
                Symbol site = null;                  // the receiver's class, if it is a final one
                if (c.meth instanceof JCFieldAccess f && f.selected.type != null && f.selected.type.hasTag(TypeTag.CLASS))
                    site = f.selected.type.tsym;
                else if (c.meth instanceof JCIdent && s != null && !outer(s) && !classes.isEmpty())
                    site = classes.peek().sym;       // a bare name: the receiver is `this`
                if (site != null && (site.flags() & Flags.FINAL) != 0 && s instanceof MethodSymbol m && !m.isStatic()
                        && !m.isConstructor()) {
                    MethodSymbol impl = m.implementation((TypeSymbol) site, types, true);
                    if (impl != null)
                        sb.append(", \"impl\": {\"owner\": ").append(TreeDump.str(flat(impl.owner))).append(", \"abstract\": ")
                          .append((impl.flags() & Flags.ABSTRACT) != 0).append(", \"sig\": ").append(TreeDump.str(sig(impl))).append("}");
                }
                sb.append("}");
            }
            if (t instanceof JCNewClass n) {
                if (n.constructor != null) sb.append(", \"sym\": ").append(sym(n.constructor));
                if (n.type != null && n.type.tsym instanceof ClassSymbol c) sb.append(", \"cls\": ").append(cls(c));
                sb.append(", \"varargs\": ").append(n.varargsElement != null);
            }
        } catch (Throwable e) {
            sb.append(", \"attrfailed\": ").append(TreeDump.str(String.valueOf(e)));
        }
    }

    /** Is the receiver of this bare instance member an enclosing instance rather than `this`? */
    boolean outer(Symbol s) {
        if (!(s instanceof VarSymbol || s instanceof MethodSymbol) || s.isStatic() || s.isConstructor()) return false;
        if (!(s.owner instanceof ClassSymbol) || classes.isEmpty()) return false;
        if (s.name.contentEquals("this") || s.name.contentEquals("super")) return false;
        ClassSymbol here = classes.peek().sym;
        return here == null || !here.isSubClass(s.owner, types);
    }

    /** Is this a static field of a superclass (no interface) of the class that the code is in? Such a class is
     *  initialized, or being initialized by this thread, whenever code of its subclass runs. */
    boolean above(Symbol s) {
        if (!(s instanceof VarSymbol) || !s.isStatic() || !(s.owner instanceof ClassSymbol o) || classes.isEmpty()) return false;
        ClassSymbol here = classes.peek().sym;
        return here != null && here != o && (o.flags() & Flags.INTERFACE) == 0 && here.isSubClass(o, types);
    }

    static void ty(StringBuilder sb, Type t) {
        String s = tyStr(t);
        if (s != null) sb.append(", \"ty\": ").append(TreeDump.str(s));
    }

    static String tyStr(Type t) {
        if (t == null) return null;
        switch (t.getTag()) {
            case BYTE: return "byte";
            case CHAR: return "char";
            case SHORT: return "short";
            case INT: return "int";
            case LONG: return "long";
            case FLOAT: return "float";
            case DOUBLE: return "double";
            case BOOLEAN: return "boolean";
            case VOID: return "void";
            case BOT: return "null";
            case ARRAY: {
                String inner = tyStr(types.elemtype(t));
                return inner == null ? null : inner + "[]";
            }
            case CLASS: {
                Type e = types.erasure(t);
                return e.hasTag(TypeTag.CLASS) ? flat(e.tsym) : tyStr(e);
            }
            case TYPEVAR: case WILDCARD: {
                Type e = types.erasure(t);
                return e == t || e.hasTag(TypeTag.TYPEVAR) ? null : tyStr(e);
            }
            case ERROR: return "?";
            default: return null;            // a method, a package, nothing: no value has such a type
        }
    }

    static String flat(Symbol s) {
        return s instanceof ClassSymbol c ? c.flatName().toString() : s.toString();
    }

    static void cv(StringBuilder sb, Type t, Object v) {
        if (v == null || t == null) return;
        switch (t.getTag()) {
            case BYTE: case CHAR: case SHORT: case INT: case LONG:
                if (v instanceof Number n) sb.append(", \"cv\": \"").append(n.longValue()).append("\"");
                break;
            case BOOLEAN:
                if (v instanceof Number n) sb.append(", \"cv\": ").append(n.intValue() != 0);
                break;
            default:
        }
    }

    static String sig(MethodSymbol m) {
        StringBuilder sb = new StringBuilder("(");
        Type e = types.erasure(m.type);
        boolean first = true;
        for (Type p : e.getParameterTypes()) {
            if (!first) sb.append(",");
            first = false;
            sb.append(tyStr(p));
        }
        return sb.append(")").toString();
    }

    static String sym(Symbol s) {
        StringBuilder sb = new StringBuilder();
        if (s instanceof MethodSymbol m) {
            long f = m.flags();
            List<String> mods = new ArrayList<>();
            if ((f & Flags.STATIC) != 0) mods.add("static");
            if ((f & Flags.FINAL) != 0) mods.add("final");
            if ((f & Flags.PRIVATE) != 0) mods.add("private");
            if ((f & Flags.ABSTRACT) != 0) mods.add("abstract");
            if ((f & Flags.NATIVE) != 0) mods.add("native");
            if ((f & Flags.DEFAULT) != 0) mods.add("default");
            if ((f & Flags.VARARGS) != 0) mods.add("varargs");
            if ((f & Flags.SIGNATURE_POLYMORPHIC) != 0) mods.add("polymorphic");
            long of = m.owner.flags();
            sb.append("{\"k\": ").append(m.isConstructor() ? "\"ctor\"" : "\"method\"")
              .append(", \"owner\": ").append(TreeDump.str(flat(m.owner)))
              .append(", \"name\": ").append(TreeDump.str(m.name.toString()))
              .append(", \"sig\": ").append(TreeDump.str(sig(m)));
            String ret = tyStr(types.erasure(m.type).getReturnType());
            sb.append(", \"ret\": ").append(ret == null ? "null" : TreeDump.str(ret))
              .append(", \"mods\": ").append(TreeDump.strs(mods))
              .append(", \"ofinal\": ").append((of & Flags.FINAL) != 0)
              .append(", \"oiface\": ").append((of & Flags.INTERFACE) != 0).append("}");
            return sb.toString();
        }
        if (s instanceof VarSymbol v) {
            String kind = v.getKind().name().toLowerCase(Locale.ROOT);
            sb.append("{\"k\": ").append(TreeDump.str(kind));
            if (v.owner instanceof ClassSymbol)
                sb.append(", \"owner\": ").append(TreeDump.str(flat(v.owner)))
                  .append(", \"static\": ").append(v.isStatic())
                  .append(", \"final\": ").append((v.flags() & Flags.FINAL) != 0);
            return sb.append("}").toString();
        }
        if (s instanceof ClassSymbol c) return "{\"k\": \"class\", \"name\": " + TreeDump.str(flat(c)) + "}";
        if (s instanceof PackageSymbol) return "{\"k\": \"package\"}";
        return null;
    }

    static String cls(ClassSymbol c) {
        long f = c.flags();
        Type sup = c.getSuperclass();
        boolean local = !(c.owner instanceof ClassSymbol || c.owner instanceof PackageSymbol);
        return "{\"k\": \"class\", \"name\": " + TreeDump.str(flat(c))
                + ", \"final\": " + ((f & Flags.FINAL) != 0)
                + ", \"iface\": " + ((f & Flags.INTERFACE) != 0)
                + ", \"abstract\": " + ((f & Flags.ABSTRACT) != 0)
                + ", \"enum\": " + ((f & Flags.ENUM) != 0)
                + ", \"inner\": " + c.hasOuterInstance()
                + ", \"local\": " + local
                + ", \"super\": " + (sup != null && sup.hasTag(TypeTag.CLASS) ? TreeDump.str(flat(sup.tsym)) : "null") + "}";
    }
}
