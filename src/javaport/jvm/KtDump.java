// Prints the PSI tree of each Kotlin source file as one line of JSON. One JVM handles a whole batch.
//
// Parser: the PSI of kotlin-compiler 2.5.0 (internal API; pinned). Reads file paths from stdin, one per line.
// First output line: {"parser": ..., "language_version": ...}. Then per file:
//   {"file": path, "ok": bool, "error": str|null, "errors": [..], "tree": NODE}
// NODE: composite {"t": element type, "c": [..]}; leaf {"t": token type, "x": text, "nl": bool}.
// A composite node has its place too, "@": [line, column, last line], from 1. It is no part of the tree.
// Beside the tree, "comments" lists every comment that holds "rattle:" (the Rattle types of cli/app/ktypes.py):
//   {"line", "col", "text", "alone": nothing else is before it on its line, "apart": an empty line follows it,
//    "decl": [type, line, column] of the outermost declaration that begins with the next token, or null}
// Whitespace and comments (KDoc included) are left out; "nl" says that a newline came before the leaf.
// Nothing is compiled or run: parse only.
import com.intellij.lang.ASTNode;
import com.intellij.openapi.Disposable;
import com.intellij.openapi.util.Disposer;
import com.intellij.psi.PsiComment;
import com.intellij.psi.PsiErrorElement;
import com.intellij.psi.PsiWhiteSpace;
import com.intellij.psi.impl.source.tree.LeafElement;
import org.jetbrains.kotlin.cli.FrontendConfigurationKeysKt;
import org.jetbrains.kotlin.cli.common.messages.MessageCollector;
import org.jetbrains.kotlin.compiler.plugin.CompilerPluginRegistrar;
import org.jetbrains.kotlin.cli.jvm.compiler.EnvironmentConfigFiles;
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment;
import org.jetbrains.kotlin.config.CommonConfigurationKeys;
import org.jetbrains.kotlin.config.CompilerConfiguration;
import org.jetbrains.kotlin.config.KotlinCompilerVersion;
import org.jetbrains.kotlin.config.LanguageVersion;
import org.jetbrains.kotlin.psi.KtFile;
import org.jetbrains.kotlin.psi.KtPsiFactory;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;

public class KtDump {
    static boolean pendingNl;
    static List<String> errors;

    public static void main(String[] args) throws Exception {
        Disposable root = Disposer.newDisposable();
        PrintStream out = new PrintStream(new BufferedOutputStream(new FileOutputStream(FileDescriptor.out), 1 << 16), false, StandardCharsets.UTF_8);
        try {
            CompilerConfiguration conf = new CompilerConfiguration();
            conf.put(CommonConfigurationKeys.MODULE_NAME, "dump");
            conf.put(CommonConfigurationKeys.MESSAGE_COLLECTOR_KEY, MessageCollector.Companion.getNONE());
            FrontendConfigurationKeysKt.setExtensionsStorage(conf, new CompilerPluginRegistrar.ExtensionStorage());
            KotlinCoreEnvironment env = KotlinCoreEnvironment.createForProduction(root, conf, EnvironmentConfigFiles.JVM_CONFIG_FILES);
            KtPsiFactory factory = new KtPsiFactory(env.getProject(), false);
            out.println("{\"parser\": " + str("kotlin-compiler " + KotlinCompilerVersion.VERSION + " PSI")
                    + ", \"language_version\": " + str(LanguageVersion.LATEST_STABLE.getVersionString()) + "}");
            out.flush();
            BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
            for (String line; (line = in.readLine()) != null; ) {
                if (line.isEmpty()) continue;
                StringBuilder b = new StringBuilder();
                b.append("{\"file\": ").append(str(line));
                try {
                    String text = Files.readString(Path.of(line), StandardCharsets.UTF_8);
                    KtFile f = factory.createFile(Path.of(line).getFileName().toString(), text);
                    errors = new ArrayList<>();
                    pendingNl = false;
                    source = text;
                    StringBuilder t = new StringBuilder();
                    comments = new ArrayList<>();
                    node(f.getNode(), t);
                    b.append(", \"ok\": ").append(errors.isEmpty()).append(", \"error\": null, \"errors\": [");
                    for (int i = 0; i < errors.size(); i++) b.append(i > 0 ? ", " : "").append(str(errors.get(i)));
                    b.append("], \"comments\": [");
                    for (int i = 0; i < comments.size(); i++) b.append(i > 0 ? ", " : "").append(comment(f.getNode(), comments.get(i)));
                    b.append("], \"tree\": ").append(t);
                } catch (Throwable e) {
                    b.append(", \"ok\": false, \"error\": ").append(str(e.toString())).append(", \"errors\": [], \"tree\": null");
                }
                b.append("}");
                out.println(b);
                out.flush();
            }
        } finally {
            out.flush();
            Disposer.dispose(root);
        }
    }

    static String source;
    static String counted;
    static int[] starts;

    /** The line, from 1, that holds this offset of `source`. */
    static int lineOf(int offset) {
        if (counted != source) {
            counted = source;
            starts = java.util.stream.IntStream.concat(java.util.stream.IntStream.of(0),
                    java.util.stream.IntStream.range(0, source.length()).filter(i -> source.charAt(i) == '\n').map(i -> i + 1)).toArray();
        }
        int i = java.util.Arrays.binarySearch(starts, offset);
        return i >= 0 ? i + 1 : -i - 1;
    }

    static List<ASTNode> comments;

    static boolean trivia(ASTNode n) {
        return n.getPsi() instanceof PsiWhiteSpace || n.getPsi() instanceof PsiComment || n.getTextLength() == 0;
    }

    /** The first token at or after this offset that is no comment and no white space, or null. */
    static ASTNode token(ASTNode n, int offset) {
        if (n.getStartOffset() + n.getTextLength() <= offset || n.getPsi() instanceof PsiComment) return null;
        if (n instanceof LeafElement) return n.getStartOffset() >= offset && !trivia(n) ? n : null;
        for (ASTNode c = n.getFirstChildNode(); c != null; c = c.getTreeNext()) {
            ASTNode got = token(c, offset);
            if (got != null) return got;
        }
        return null;
    }

    static String comment(ASTNode root, ASTNode c) {
        int from = c.getStartOffset(), to = from + c.getTextLength();
        int bol = source.lastIndexOf('\n', from - 1);
        ASTNode next = token(root, to), decl = null;
        boolean apart = next != null && source.substring(to, next.getStartOffset()).matches("(?s).*\n[ \t\r]*\n.*");
        if (next != null) {
            for (ASTNode p = next.getTreeParent(); p != null; p = p.getTreeParent()) {
                if (token(p, p.getStartOffset()) != next) break;
                String t = p.getElementType().toString();
                if (t.equals("CLASS") || t.equals("FUN") || t.equals("FUNCTION") || t.equals("PROPERTY") || t.equals("OBJECT_DECLARATION") || t.equals("TYPEALIAS")) decl = p;
            }
        }
        String d = decl == null ? "null" : "[" + str(decl.getElementType().toString()) + ", " + lineOf(decl.getStartOffset()) + ", "
                + (decl.getStartOffset() - source.lastIndexOf('\n', decl.getStartOffset() - 1)) + "]";
        return "{\"line\": " + lineOf(from) + ", \"col\": " + (from - bol) + ", \"text\": " + str(c.getText())
                + ", \"alone\": " + source.substring(bol + 1, from).isBlank() + ", \"apart\": " + apart + ", \"decl\": " + d + "}";
    }

    static void node(ASTNode n, StringBuilder b) {
        if (n instanceof LeafElement) {
            b.append("{\"t\": ").append(str(n.getElementType().toString())).append(", \"x\": ").append(str(n.getText()))
                    .append(", \"nl\": ").append(pendingNl).append("}");
            pendingNl = false;
            return;
        }
        if (n.getPsi() instanceof PsiErrorElement e) errors.add(e.getErrorDescription() + " at " + n.getStartOffset());
        int from = n.getStartOffset(), to = from + n.getTextLength();
        int bol = source.lastIndexOf('\n', from - 1);
        b.append("{\"t\": ").append(str(n.getElementType().toString())).append(", \"@\": [").append(lineOf(from)).append(", ")
                .append(from - bol).append(", ").append(lineOf(Math.max(from, to - 1))).append("], \"c\": [");
        boolean first = true;
        for (ASTNode c = n.getFirstChildNode(); c != null; c = c.getTreeNext()) {
            Object p = c.getPsi();
            if (p instanceof PsiWhiteSpace || p instanceof PsiComment) {
                if (c.getText().indexOf('\n') >= 0) pendingNl = true;
                if (p instanceof PsiComment && c.getText().contains("rattle:")) comments.add(c);
                continue;
            }
            if (!first) b.append(", ");
            first = false;
            node(c, b);
        }
        b.append("]}");
    }

    static String str(String s) {
        StringBuilder b = new StringBuilder(s.length() + 2).append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"' -> b.append("\\\"");
                case '\\' -> b.append("\\\\");
                case '\n' -> b.append("\\n");
                case '\r' -> b.append("\\r");
                case '\t' -> b.append("\\t");
                default -> {
                    if (c < 0x20 || Character.isSurrogate(c)) b.append(String.format("\\u%04x", (int) c));
                    else b.append(c);
                }
            }
        }
        return b.append('"').toString();
    }
}
