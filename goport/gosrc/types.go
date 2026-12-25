// The part of dump that knows types with a condition (`//rattle:type`): which types have one, and every place where Go
// itself can make a value of such a type. golower.py puts an obligation at each such place that it can lower; `makes`
// is the list for code that it cannot, so that nothing is made in silence.
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/constant"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

type bounds struct {
	text  string
	conds []any
	why   string // the condition is not understood, for this reason
}

func join(must map[types.Object]string, o types.Object, text string) {
	if o != nil {
		if old := must[o]; old != "" {
			text = "(" + old + ") && (" + text + ")"
		}
		must[o] = text
	}
}

func keys(m map[string]bool) []string {
	out := []string{}
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// safe says whether `//rattle:safe` stands above a function: all of it has to be covered, though no type asks for it.
func safe(doc *ast.CommentGroup) bool {
	if doc != nil {
		for _, c := range doc.List {
			if strings.TrimSpace(c.Text) == directive+"safe" {
				return true
			}
		}
	}
	return false
}

// inSignature says whether a function takes or gives, at any depth, a value of a type with a condition.
func (d *dumper) inSignature(s *types.Signature) bool {
	seen := map[types.Type]bool{}
	for _, t := range []*types.Tuple{s.Params(), s.Results()} {
		for i := 0; i < t.Len(); i++ {
			if d.inside(t.At(i).Type(), seen) {
				return true
			}
		}
	}
	return s.Recv() != nil && d.inside(s.Recv().Type(), seen)
}

// cover says why all of a function of this package has to be covered: "" if nothing in it asks for that.
func (d *dumper) cover(fd *ast.FuncDecl) string {
	if safe(fd.Doc) {
		return "is marked //rattle:safe"
	}
	if f, ok := d.info.Defs[fd.Name].(*types.Func); ok && d.inSignature(f.Signature()) {
		return "has a Rattle type in its signature"
	}
	found := ""
	ast.Inspect(fd, func(n ast.Node) bool {
		if i, ok := n.(*ast.Ident); ok && found == "" {
			if t, ok := d.info.Uses[i].(*types.TypeName); ok && d.inside(t.Type(), map[types.Type]bool{}) {
				found = "uses the Rattle type " + i.Name
			}
		}
		return found == ""
	})
	return found
}

// promise is what another package says of a function of its own: "covered" (its own build has checked all of it),
// "trusted", "std" for the standard library, or "" for nothing.
func (d *dumper) promise(f *types.Func) string {
	if f.Pkg() == nil || f.Pkg() == d.pkg {
		return ""
	}
	p := d.fset.Position(f.Origin().Pos())
	if first, _, _ := strings.Cut(f.Pkg().Path(), "/"); !strings.Contains(first, ".") && (!filepath.IsAbs(p.Filename) || *goroot != "" && strings.HasPrefix(p.Filename, *goroot)) {
		return "std"
	}
	d.other(p.Filename)
	switch said := d.said[fmt.Sprintf("%s:%d", p.Filename, p.Line)]; {
	case said != "":
		return said
	case d.inSignature(f.Signature()):
		return "covered"
	}
	return ""
}

// stores lists the stores into a map that may be nil: any but a local that is only ever set to a new map.
func (d *dumper) stores(fd *ast.FuncDecl) []any {
	out := []any{}
	fresh := map[types.Object]bool{} // false: also something else
	set := func(l ast.Expr, r ast.Expr) {
		if l == nil {
			return
		}
		id, ok := ast.Unparen(l).(*ast.Ident)
		if !ok {
			return
		}
		o := d.info.Defs[id]
		if o == nil {
			o = d.info.Uses[id]
		}
		made := false
		if r != nil {
			switch x := ast.Unparen(r).(type) {
			case *ast.CompositeLit:
				made = true
			case *ast.CallExpr:
				made = d.info.Types[x.Fun].IsBuiltin() && types.ExprString(x.Fun) == "make"
			}
		}
		if old, ok := fresh[o]; ok {
			made = made && old
		}
		fresh[o] = made
	}
	ast.Inspect(fd, func(n ast.Node) bool {
		switch x := n.(type) {
		case *ast.AssignStmt:
			for i, l := range x.Lhs {
				if len(x.Lhs) == len(x.Rhs) {
					set(l, x.Rhs[i])
				} else {
					set(l, nil)
				}
			}
		case *ast.ValueSpec:
			for i, l := range x.Names {
				if len(x.Names) == len(x.Values) {
					set(l, x.Values[i])
				} else {
					set(l, nil)
				}
			}
		case *ast.RangeStmt:
			set(x.Key, nil)
			set(x.Value, nil)
		case *ast.UnaryExpr:
			if x.Op == token.AND {
				set(x.X, nil)
			}
		}
		return true
	})
	at := func(l ast.Expr) {
		if l == nil {
			return
		}
		x, ok := ast.Unparen(l).(*ast.IndexExpr)
		if !ok {
			return
		}
		if _, ok := under(d.info.TypeOf(x.X)).(*types.Map); !ok {
			return
		}
		if id, ok := ast.Unparen(x.X).(*ast.Ident); ok && fresh[d.info.Uses[id]] {
			return
		}
		p := d.fset.Position(x.Pos())
		out = append(out, []any{p.Filename, p.Line, p.Column, "the map may be nil, and a store into it would panic: make it here, or copy it into a new one"})
	}
	ast.Inspect(fd, func(n ast.Node) bool {
		switch x := n.(type) {
		case *ast.AssignStmt:
			for _, l := range x.Lhs {
				at(l)
			}
		case *ast.IncDecStmt:
			at(x.X)
		case *ast.RangeStmt:
			at(x.Key)
			at(x.Value)
		}
		return true
	})
	return out
}

// trusted returns the reason that `//rattle:trust REASON` above a function gives.
func trusted(fd *ast.FuncDecl) string {
	if fd.Doc != nil {
		for _, c := range fd.Doc.List {
			if text, ok := strings.CutPrefix(c.Text, directive+"trust "); ok {
				return strings.TrimSpace(text)
			}
		}
	}
	return ""
}

// bounds is the condition of a type. For a type of another package the comment is read from its source: Go's export
// data says where that is and leaves comments out.
func (d *dumper) bounds(t types.Type) bounds {
	n, ok := types.Unalias(t).(*types.Named)
	if !ok || n.Obj().Pkg() == nil {
		return bounds{}
	}
	n = n.Origin()
	if b, ok := d.conds[n]; ok {
		return b
	}
	text, o := d.must[n.Obj()], n.Obj()
	if o.Pkg() != d.pkg && d.pkg != nil {
		p := d.fset.Position(o.Pos()).Filename
		if first, _, _ := strings.Cut(o.Pkg().Path(), "/"); p != "" && (strings.Contains(first, ".") || filepath.IsAbs(p)) && !(*goroot != "" && strings.HasPrefix(p, *goroot)) {
			text = d.other(p)[o.Name()]
		}
	}
	b := bounds{text: text}
	if text != "" {
		b.conds, b.why = d.condition(text, o.Pkg())
	}
	d.conds[n] = b
	return b
}

func (d *dumper) other(path string) map[string]string {
	if got, ok := d.far[path]; ok {
		return got
	}
	out := map[string]string{}
	d.far[path] = out
	fset := token.NewFileSet()
	f, err := parser.ParseFile(fset, path, nil, parser.SkipObjectResolution|parser.ParseComments)
	if err != nil {
		d.blind[path] = true
		return out
	}
	for _, decl := range f.Decls {
		if fd, ok := decl.(*ast.FuncDecl); ok {
			at := fmt.Sprintf("%s:%d", path, fset.Position(fd.Name.Pos()).Line)
			if trusted(fd) != "" {
				d.said[at] = "trusted"
			} else if safe(fd.Doc) {
				d.said[at] = "covered"
			}
		}
	}
	directives(fset, f, func(name *ast.Ident, text string) {
		if old := out[name.Name]; old != "" {
			text = "(" + old + ") && (" + text + ")"
		}
		out[name.Name] = text
	})
	return out
}

// meets says whether a number meets a condition. A condition that is not understood is met by nothing.
func (b bounds) meets(v constant.Value) bool {
	if b.why != "" {
		return false
	}
	op := map[string]token.Token{"lt": token.LSS, "le": token.LEQ, "gt": token.GTR, "ge": token.GEQ, "eq": token.EQL, "ne": token.NEQ}
	for _, c := range b.conds {
		c := c.([]any)
		if !constant.Compare(constant.ToInt(v), op[c[0].(string)], constant.MakeFromLiteral(c[1].(string), token.INT, 0)) {
			return false
		}
	}
	return true
}

// holds is the condition's text if t itself is a type with one.
func (d *dumper) holds(t types.Type) string {
	if t == nil {
		return ""
	}
	return d.bounds(t).text
}

// zero names a type with a condition that the zero value of t breaks: t itself, or a field or an item of it.
func (d *dumper) zero(t types.Type) string {
	if t == nil {
		return ""
	}
	if b := d.bounds(t); b.text != "" {
		if !b.meets(constant.MakeInt64(0)) {
			return types.TypeString(t, func(*types.Package) string { return "" })
		}
		return ""
	}
	switch u := t.Underlying().(type) {
	case *types.Struct:
		for i := 0; i < u.NumFields(); i++ {
			if s := d.zero(u.Field(i).Type()); s != "" {
				return s
			}
		}
	case *types.Array:
		if u.Len() > 0 {
			return d.zero(u.Elem())
		}
	}
	return ""
}

// inside says whether t is or holds, at any depth that a type argument or a pointer gives access to, a type with a condition.
func (d *dumper) inside(t types.Type, seen map[types.Type]bool) bool {
	if t == nil || seen[t] {
		return false
	}
	seen[t] = true
	if d.holds(t) != "" {
		return true
	}
	switch u := t.Underlying().(type) {
	case *types.Pointer:
		return d.inside(u.Elem(), seen)
	case *types.Slice:
		return d.inside(u.Elem(), seen)
	case *types.Array:
		return d.inside(u.Elem(), seen)
	case *types.Map:
		return d.inside(u.Key(), seen) || d.inside(u.Elem(), seen)
	case *types.Chan:
		return d.inside(u.Elem(), seen)
	case *types.Struct:
		for i := 0; i < u.NumFields(); i++ {
			if d.inside(u.Field(i).Type(), seen) {
				return true
			}
		}
	}
	return false
}

// under is a type's underlying type, and nil where the type checker gave no type (an error in the code).
func under(t types.Type) types.Type {
	if t == nil {
		return nil
	}
	return t.Underlying()
}

func deref(t types.Type) types.Type {
	if p, ok := t.(*types.Pointer); ok {
		return p.Elem().Underlying()
	}
	return t
}

// within says whether a slice expression's upper end is written so that it cannot pass the length.
func within(x *ast.SliceExpr, info *types.Info) bool {
	if v := info.Types[x.High].Value; v != nil {
		return constant.Sign(v) == 0
	}
	e := ast.Unparen(x.High)
	if b, ok := e.(*ast.BinaryExpr); ok && b.Op == token.SUB {
		if v := info.Types[b.Y].Value; v == nil || constant.Sign(v) < 0 {
			return false
		}
		e = ast.Unparen(b.X)
	}
	c, ok := e.(*ast.CallExpr)
	return ok && len(c.Args) == 1 && info.Types[c.Fun].IsBuiltin() && types.ExprString(c.Fun) == "len" && types.ExprString(c.Args[0]) == types.ExprString(x.X)
}

// makes lists the places below n where a value of a type with a condition is made and is not a constant that meets it.
func (d *dumper) makes(n ast.Node) []any {
	out := []any{}
	operand := map[ast.Expr]bool{} // only the whole of an operation is a value of the type: x+200-150 as x+50 is
	say := func(at ast.Node, what string) {
		p := d.fset.Position(at.Pos())
		out = append(out, []any{p.Filename, p.Line, p.Column, what})
	}
	short := func(t types.Type) string { return types.TypeString(t, func(*types.Package) string { return "" }) }
	zero := func(at ast.Node, t types.Type, how string) {
		if s := d.zero(t); s != "" {
			say(at, how+" makes a zero "+s+", and "+s+" does not allow 0")
		}
	}
	made := func(e ast.Expr, t types.Type) {
		b := d.bounds(t)
		if b.text == "" || operand[e] {
			return
		}
		if v := d.info.Types[e].Value; v != nil {
			if !b.meets(v) {
				say(e, fmt.Sprintf("%s breaks %s (%s)", v.ExactString(), short(t), b.text))
			}
			return
		}
		say(e, "a "+short(t)+" ("+b.text+") is made here")
	}
	ast.Inspect(n, func(n ast.Node) bool {
		if e, ok := n.(ast.Expr); ok && operand[e] {
			if p, ok := e.(*ast.ParenExpr); ok {
				operand[p.X] = true
			}
		}
		switch x := n.(type) {
		case *ast.BinaryExpr:
			operand[x.X], operand[x.Y] = true, true
		case *ast.UnaryExpr:
			operand[x.X] = true
		case *ast.CaseClause:
			for _, e := range x.List {
				operand[e] = true
			}
		}
		switch x := n.(type) {
		case *ast.FuncType:
			if x.Results != nil {
				for _, f := range x.Results.List {
					if len(f.Names) > 0 {
						zero(f, d.info.TypeOf(f.Type), "a named result")
					}
				}
			}
		case *ast.ValueSpec:
			if len(x.Values) == 0 && x.Type != nil {
				for _, name := range x.Names {
					if _, ok := d.info.Defs[name].(*types.Var); ok {
						zero(name, d.info.TypeOf(x.Type), "a var with no value")
					}
				}
			}
			for _, name := range x.Names {
				if c, ok := d.info.Defs[name].(*types.Const); ok && c.Val() != nil {
					if b := d.bounds(c.Type()); b.text != "" && !b.meets(c.Val()) {
						say(name, fmt.Sprintf("%s breaks %s (%s)", c.Val().ExactString(), short(c.Type()), b.text))
					}
				}
			}
		case *ast.IncDecStmt:
			made(x.X, d.info.TypeOf(x.X))
		case *ast.AssignStmt:
			if x.Tok != token.ASSIGN && x.Tok != token.DEFINE {
				made(x.Lhs[0], d.info.TypeOf(x.Lhs[0]))
			}
			if len(x.Rhs) == 1 && len(x.Lhs) == 2 {
				if t, ok := ast.Unparen(x.Rhs[0]).(*ast.TypeAssertExpr); ok && t.Type != nil {
					zero(t, d.info.TypeOf(t.Type), "a type assertion that may fail")
				}
			}
		case *ast.RangeStmt:
			if t := d.info.TypeOf(x.X); t != nil && d.holds(t) != "" {
				say(x, "a range over a "+short(t)+" makes values of it from 0")
			}
		case *ast.CompositeLit:
			switch u := deref(under(d.info.TypeOf(x))).(type) { // {..} in a []*T is an &T{..}
			case *types.Struct:
				given := map[string]bool{}
				for _, e := range x.Elts {
					if kv, ok := e.(*ast.KeyValueExpr); ok {
						if id, ok := kv.Key.(*ast.Ident); ok {
							given[id.Name] = true
						}
					}
				}
				if len(x.Elts) == 0 || len(given) > 0 {
					for i := 0; i < u.NumFields(); i++ {
						if f := u.Field(i); !given[f.Name()] {
							zero(x, f.Type(), "the missing field "+f.Name())
						}
					}
				}
			case *types.Array:
				if int64(len(x.Elts)) < u.Len() {
					zero(x, u.Elem(), "a missing item")
				}
			case *types.Slice:
				for _, e := range x.Elts {
					if _, ok := e.(*ast.KeyValueExpr); ok {
						zero(x, u.Elem(), "a gap between the items")
						break
					}
				}
			}
		case *ast.IndexExpr:
			if t := d.info.TypeOf(x.X); t != nil && !d.info.Types[x.X].IsType() {
				if m, ok := t.Underlying().(*types.Map); ok {
					zero(x, m.Elem(), "a map without the key")
				}
			}
		case *ast.SliceExpr:
			if s, ok := under(d.info.TypeOf(x.X)).(*types.Slice); ok && x.High != nil && !within(x, d.info) {
				zero(x, s.Elem(), "a slice that may pass the length, up to the capacity,")
			}
		case *ast.Ident:
			if tv := d.info.Types[x]; tv.Value != nil {
				made(x, tv.Type)
			}
			if in, ok := d.info.Instances[x]; ok {
				for i := 0; i < in.TypeArgs.Len(); i++ {
					if t := in.TypeArgs.At(i); d.inside(t, map[types.Type]bool{}) {
						say(x, "generic code is given "+short(t)+", and what it makes of it is not checked")
					}
				}
			}
		case ast.Expr:
			tv := d.info.Types[x]
			if u, ok := x.(*ast.UnaryExpr); ok && u.Op == token.ARROW {
				t := tv.Type
				if tu, ok := t.(*types.Tuple); ok {
					t = tu.At(0).Type()
				}
				zero(x, t, "a closed channel")
				return true
			}
			call, isCall := x.(*ast.CallExpr)
			if isCall {
				fun := d.info.Types[call.Fun]
				if fun.IsBuiltin() {
					id, _ := ast.Unparen(call.Fun).(*ast.Ident)
					if id != nil && id.Name == "new" {
						if d.info.Types[call.Args[0]].IsType() {
							zero(x, d.info.TypeOf(call.Args[0]), "new")
						}
					}
					if id != nil && id.Name == "clear" {
						if s, ok := under(d.info.TypeOf(call.Args[0])).(*types.Slice); ok {
							zero(x, s.Elem(), "clear")
						}
					}
					if id != nil && id.Name == "make" && len(call.Args) > 1 {
						if s, ok := under(d.info.TypeOf(x)).(*types.Slice); ok {
							if v := d.info.Types[call.Args[1]].Value; v == nil || constant.Sign(v) != 0 {
								zero(x, s.Elem(), "make")
							}
						}
					}
					return true
				}
				if fun.IsType() && tv.Value == nil {
					to, from := tv.Type, d.info.TypeOf(call.Args[0])
					if p, ok := under(to).(*types.Pointer); ok && from != nil {
						if q, ok := under(from).(*types.Pointer); ok && !types.Identical(p.Elem(), q.Elem()) &&
							(d.inside(p, map[types.Type]bool{}) || d.inside(q, map[types.Type]bool{})) {
							say(x, "a pointer is converted between "+short(from)+" and "+short(to)+": what is stored through it is not checked")
						} else if !ok && d.inside(p, map[types.Type]bool{}) {
							say(x, "a pointer to "+short(p.Elem())+" is made from "+short(from))
						}
					}
					if to == nil || from != nil && types.Identical(to, from) {
						return true
					}
				}
			}
			_, isBinary := x.(*ast.BinaryExpr)
			_, isUnary := x.(*ast.UnaryExpr)
			if tv.Type != nil && (tv.Value != nil || isBinary || isUnary || isCall && d.info.Types[call.Fun].IsType()) {
				if _, paren := x.(*ast.ParenExpr); !paren {
					made(x, tv.Type)
				}
			}
			return tv.Value == nil
		}
		return true
	})
	return out
}

// toolexec stands between `go build` and its tools. It runs the tool as it is. After the compiler has accepted a
// package that has types with a condition, that uses one, or that has a function marked //rattle:safe, it hands
// the package to the checker, and a value that is not shown to meet its type's condition is an error of the build like any other.
func toolexec(args []string) int {
	self, err := os.Executable()
	if err != nil || len(args) == 0 {
		fmt.Fprintln(os.Stderr, "rattle-go: this program is for go build -toolexec")
		return 2
	}
	if len(args) > 1 && strings.TrimSuffix(filepath.Base(args[0]), ".exe") == "compile" && args[1] == "-V=full" {
		out, err := exec.Command(args[0], args[1:]...).Output()
		if err != nil {
			return failed(err)
		}
		var c config
		if err := c.read(self); err != nil {
			fmt.Fprintln(os.Stderr, "rattle-go:", err)
			return 2
		}
		fmt.Printf("%s +rattle %s\n", strings.TrimSpace(string(out)), c.ID) // a part of the name of every result in Go's cache
		return 0
	}
	cmd := exec.Command(args[0], args[1:]...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	if err := cmd.Run(); err != nil {
		return failed(err)
	}
	if strings.TrimSuffix(filepath.Base(args[0]), ".exe") != "compile" {
		return 0
	}
	return gate(self, args[1:])
}

func failed(err error) int {
	if e, ok := err.(*exec.ExitError); ok && e.ExitCode() > 0 {
		return e.ExitCode()
	}
	fmt.Fprintln(os.Stderr, "rattle-go:", err)
	return 2
}

type config struct {
	Command []string // the checker; the package's file is added
	ID      string
	Goroot  string
}

func (c *config) read(self string) error {
	raw, err := os.ReadFile(strings.TrimSuffix(self, ".exe") + ".json")
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, c)
}

func gate(self string, args []string) int {
	var files []string
	path, cfg := "main", ""
	for i, a := range args {
		name, v, has := strings.Cut(a, "=")
		if !has && i+1 < len(args) {
			v = args[i+1]
		}
		switch name {
		case "-std", "-+":
			return 0 // the standard library
		case "-p":
			path = v
		case "-importcfg":
			cfg = v
		}
		if strings.HasSuffix(a, ".go") && !strings.HasPrefix(a, "-") && (i == 0 || args[i-1] != "-p") { // a package path may end in .go too
			files = append(files, a)
		}
	}
	var c config
	err := c.read(self)
	if err == nil && len(files) > 0 {
		*goroot = c.Goroot
		var out M
		if out, err = pack(path, cfg, files); err == nil && out != nil {
			var raw []byte
			if raw, err = json.Marshal(out); err == nil {
				cmd := exec.Command(c.Command[0], c.Command[1:]...)
				cmd.Stdin, cmd.Stdout, cmd.Stderr = strings.NewReader(string(raw)), os.Stderr, os.Stderr
				if err := cmd.Run(); err != nil {
					return failed(err)
				}
			}
		}
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "rattle-go:", err)
		return 2
	}
	return 0
}

// pack reads a package with the export data that the compiler was given. nil: it has nothing to do with such types.
func pack(path, cfg string, files []string) (M, error) {
	where, other := map[string]string{}, map[string]string{}
	raw, err := os.ReadFile(cfg)
	if err != nil {
		return nil, err
	}
	for _, line := range strings.Split(string(raw), "\n") {
		word, rest, _ := strings.Cut(line, " ")
		if from, to, ok := strings.Cut(rest, "="); ok && word == "packagefile" {
			where[from] = to
		} else if ok && word == "importmap" {
			other[from] = to
		}
	}
	fset := token.NewFileSet()
	imp := importer.ForCompiler(fset, "gc", func(p string) (io.ReadCloser, error) {
		if to, ok := other[p]; ok {
			p = to
		}
		if where[p] == "" {
			return nil, fmt.Errorf("no export data for %s", strconv.Quote(p))
		}
		return os.Open(where[p])
	})
	c := &checker{fset, imp, true}
	out := c.check(path, files, func(string, int) bool { return true })
	if errs := out["errors"].([]string); len(errs) > 0 {
		return nil, fmt.Errorf("%s was compiled, and could not be read for its types: %s", path, errs[0])
	}
	has := len(out["stray"].([]string)) > 0
	for _, t := range out["types"].([]any) {
		m, _ := t.(M)
		has = has || m["mustnot"] != nil
	}
	for _, x := range out["funcs"].([]any) {
		f, _ := x.(M)
		has = has || f["cover"] != nil && f["cover"] != "" // //rattle:safe asks for it in a package without such a type too
	}
	if !has && len(out["blind"].([]string)) == 0 {
		return nil, nil
	}
	out["header"] = header()
	return out, nil
}
