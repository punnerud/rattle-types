// Command dump writes Go functions as JSON: the syntax tree of go/parser with the types and constant values of
// go/types on every expression. goport/godump.py runs it; goport/golower.py reads its output.
// Standard library only. It parses and type-checks; it never compiles or runs the code it reads.
//
//	dump -goroot DIR files a.go b.go ...   the files as one package, every function
//	dump -goroot DIR list                  every function declaration of the standard library (GOROOT/src without cmd)
//	dump -goroot DIR pick picks.json       {"import/path": ["file.go:line", ...]}: these declarations, type-checked
package main

import (
	"bufio"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"go/ast"
	"go/build"
	"go/constant"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"runtime"
	"sort"
	"strings"
)

type M = map[string]any

var (
	goroot = flag.String("goroot", "", "the Go tree whose standard library is read")
	sizes  = types.SizesFor("gc", runtime.GOARCH)
)

type dumper struct {
	fset  *token.FileSet
	info  *types.Info
	pkg   *types.Package
	types []any
	tid   map[types.Type]int
	oid   map[types.Object]int
}

func (d *dumper) typ(t types.Type) int {
	if t == nil {
		return -1
	}
	if id, ok := d.tid[t]; ok {
		return id
	}
	id := len(d.types)
	d.tid[t] = id
	d.types = append(d.types, nil)
	var m M
	switch t := t.(type) {
	case *types.Basic:
		m = M{"k": "basic", "n": t.Name()}
	case *types.Named:
		name := t.Obj().Name()
		if p := t.Obj().Pkg(); p != nil {
			name = p.Path() + "." + name
		}
		m = M{"k": "named", "n": name, "u": d.typ(t.Underlying()), "methods": t.NumMethods(), "targs": t.TypeArgs().Len() > 0 || t.TypeParams().Len() > 0}
	case *types.Alias:
		m = M{"k": "alias", "u": d.typ(types.Unalias(t))}
	case *types.Pointer:
		m = M{"k": "ptr", "e": d.typ(t.Elem())}
	case *types.Slice:
		m = M{"k": "slice", "e": d.typ(t.Elem())}
	case *types.Array:
		m = M{"k": "array", "len": t.Len(), "e": d.typ(t.Elem())}
	case *types.Map:
		m = M{"k": "map", "key": d.typ(t.Key()), "e": d.typ(t.Elem())}
	case *types.Chan:
		m = M{"k": "chan"}
	case *types.Struct:
		fields := []any{}
		for i := 0; i < t.NumFields(); i++ {
			f := t.Field(i)
			fields = append(fields, M{"n": f.Name(), "t": d.typ(f.Type()), "emb": f.Embedded()})
		}
		m = M{"k": "struct", "fields": fields}
	case *types.Tuple:
		items := []int{}
		for i := 0; i < t.Len(); i++ {
			items = append(items, d.typ(t.At(i).Type()))
		}
		m = M{"k": "tuple", "items": items}
	case *types.Signature:
		ps, rs := []int{}, []int{}
		for i := 0; i < t.Params().Len(); i++ {
			ps = append(ps, d.typ(t.Params().At(i).Type()))
		}
		for i := 0; i < t.Results().Len(); i++ {
			rs = append(rs, d.typ(t.Results().At(i).Type()))
		}
		m = M{"k": "func", "params": ps, "results": rs, "variadic": t.Variadic(), "generic": t.TypeParams().Len() > 0 || t.RecvTypeParams().Len() > 0}
		if t.Recv() != nil {
			m["recv"] = d.typ(t.Recv().Type())
		}
	case *types.Interface:
		m = M{"k": "iface", "empty": t.Empty()}
	case *types.TypeParam:
		m = M{"k": "typeparam"}
	default:
		m = M{"k": "other", "s": t.String()}
	}
	d.types[id] = m
	return id
}

func (d *dumper) object(id *ast.Ident) M {
	obj := d.info.Uses[id]
	def := false
	if obj == nil {
		obj = d.info.Defs[id]
		def = obj != nil
	}
	if obj == nil {
		return nil
	}
	n, ok := d.oid[obj]
	if !ok {
		n = len(d.oid) + 1
		d.oid[obj] = n
	}
	m := M{"id": n}
	if def {
		m["def"] = true
	}
	switch o := obj.(type) {
	case *types.Var:
		m["k"] = "var"
		m["t"] = d.typ(o.Type())
		switch {
		case o.IsField():
			m["where"] = "field"
		case o.Parent() != nil && o.Parent().Parent() == types.Universe:
			m["where"] = "package"
		default:
			m["where"] = "local"
		}
	case *types.Const:
		m["k"] = "const"
	case *types.Func:
		m["k"] = "func"
		m["full"] = o.FullName()
		m["t"] = d.typ(o.Type())
		sig := o.Type().(*types.Signature)
		m["method"] = sig.Recv() != nil
		m["same"] = o.Pkg() == d.pkg
		m["variadic"] = sig.Variadic()
		m["generic"] = sig.TypeParams().Len() > 0
	case *types.TypeName:
		m["k"] = "type"
	case *types.Builtin:
		m["k"] = "builtin"
	case *types.Nil:
		m["k"] = "nil"
	case *types.PkgName:
		m["k"] = "pkg"
		m["path"] = o.Imported().Path()
	default:
		m["k"] = "other"
	}
	return m
}

var (
	posType  = reflect.TypeOf(token.NoPos)
	nodeType = reflect.TypeOf((*ast.Node)(nil)).Elem()
	exprType = reflect.TypeOf((*ast.Expr)(nil)).Elem()
	skip     = map[string]bool{"Doc": true, "Comment": true, "Obj": true, "Scope": true, "Unresolved": true, "Comments": true,
		"Imports": true, "FileStart": true, "FileEnd": true, "GoVersion": true}
	posFlag = map[string]bool{"Ellipsis": true, "Assign": true, "Lparen": true}
)

func (d *dumper) value(v reflect.Value) any {
	switch v.Kind() {
	case reflect.Interface:
		if v.IsNil() {
			return nil
		}
		return d.value(v.Elem())
	case reflect.Ptr:
		if v.IsNil() {
			return nil
		}
		if v.Type().Implements(nodeType) || v.Elem().Kind() == reflect.Struct {
			return d.node(v)
		}
		return nil
	case reflect.Slice:
		out := make([]any, 0, v.Len())
		for i := 0; i < v.Len(); i++ {
			out = append(out, d.value(v.Index(i)))
		}
		return out
	case reflect.String:
		return v.String()
	case reflect.Bool:
		return v.Bool()
	case reflect.Int, reflect.Int64:
		if v.Type() == reflect.TypeOf(token.ILLEGAL) {
			return token.Token(v.Int()).String()
		}
		return v.Int()
	}
	return nil
}

func (d *dumper) node(v reflect.Value) any {
	s := v.Elem()
	m := M{"k": s.Type().Name()}
	if n, ok := v.Interface().(ast.Node); ok && n.Pos().IsValid() {
		p := d.fset.Position(n.Pos())
		m["@"] = []int{p.Line, p.Column}
	}
	for i := 0; i < s.NumField(); i++ {
		f := s.Type().Field(i)
		if skip[f.Name] || !f.IsExported() {
			continue
		}
		if f.Type == posType {
			if posFlag[f.Name] {
				m[f.Name] = token.Pos(s.Field(i).Int()).IsValid()
			}
			continue
		}
		m[f.Name] = d.value(s.Field(i))
	}
	if e, ok := v.Interface().(ast.Expr); ok {
		if tv, ok := d.info.Types[e]; ok {
			m["t"] = d.typ(tv.Type)
			if tv.IsType() {
				m["mode"] = "type"
			} else if tv.IsBuiltin() {
				m["mode"] = "builtin"
			} else if tv.IsVoid() {
				m["mode"] = "void"
			}
			if tv.Value != nil {
				switch tv.Value.Kind() {
				case constant.Bool:
					m["v"] = []any{"b", constant.BoolVal(tv.Value)}
				case constant.String:
					m["v"] = []any{"s", hex.EncodeToString([]byte(constant.StringVal(tv.Value)))}
				case constant.Int:
					m["v"] = []any{"i", tv.Value.ExactString()}
				default:
					m["v"] = []any{"f", tv.Value.ExactString()}
				}
			}
		}
		if id, ok := e.(*ast.Ident); ok {
			if o := d.object(id); o != nil {
				m["o"] = o
			}
			if _, ok := d.info.Instances[id]; ok {
				m["inst"] = true
			}
		}
		if sel, ok := e.(*ast.SelectorExpr); ok {
			if s, ok := d.info.Selections[sel]; ok {
				m["sel"] = []string{"field", "method", "methodexpr"}[s.Kind()]
				m["depth"] = len(s.Index())
				m["recvt"] = d.typ(s.Recv())
			}
		}
	}
	return m
}

func (d *dumper) function(fd *ast.FuncDecl, file string) M {
	out := M{"name": fd.Name.Name, "file": file, "line": d.fset.Position(fd.Pos()).Line, "body": fd.Body != nil}
	if fn, ok := d.info.Defs[fd.Name].(*types.Func); ok {
		sig := fn.Type().(*types.Signature)
		ps, rs := []int{}, []int{}
		for i := 0; i < sig.Params().Len(); i++ {
			ps = append(ps, d.typ(sig.Params().At(i).Type()))
		}
		for i := 0; i < sig.Results().Len(); i++ {
			rs = append(rs, d.typ(sig.Results().At(i).Type()))
		}
		s := M{"params": ps, "results": rs, "variadic": sig.Variadic(), "generic": sig.TypeParams().Len() > 0 || sig.RecvTypeParams().Len() > 0}
		if sig.Recv() != nil {
			s["recv"] = d.typ(sig.Recv().Type())
		}
		out["sig"] = s
	}
	out["decl"] = d.node(reflect.ValueOf(fd))
	return out
}

type checker struct {
	fset *token.FileSet
	imp  types.Importer
}

// check type-checks the files as one package and dumps the declarations that want() accepts.
func (c *checker) check(path string, names []string, want func(file string, line int) bool) M {
	var files []*ast.File
	var errs []string
	for _, n := range names {
		f, err := parser.ParseFile(c.fset, n, nil, parser.SkipObjectResolution)
		if err != nil {
			errs = append(errs, err.Error())
		}
		if f != nil {
			files = append(files, f)
		}
	}
	info := &types.Info{Types: map[ast.Expr]types.TypeAndValue{}, Defs: map[*ast.Ident]types.Object{}, Uses: map[*ast.Ident]types.Object{},
		Selections: map[*ast.SelectorExpr]*types.Selection{}, Instances: map[*ast.Ident]types.Instance{}}
	conf := types.Config{Importer: c.imp, Sizes: sizes, FakeImportC: true, Error: func(err error) {
		if len(errs) < 200 {
			errs = append(errs, err.Error())
		}
	}}
	pkg, _ := conf.Check(path, c.fset, files, info)
	d := &dumper{fset: c.fset, info: info, pkg: pkg, tid: map[types.Type]int{}, oid: map[types.Object]int{}}
	funcs := []any{}
	for _, f := range files {
		file := filepath.Base(c.fset.Position(f.Pos()).Filename)
		for _, decl := range f.Decls {
			if fd, ok := decl.(*ast.FuncDecl); ok && want(file, c.fset.Position(fd.Pos()).Line) {
				funcs = append(funcs, d.function(fd, file))
			}
		}
	}
	return M{"path": path, "errors": errs, "types": d.types, "funcs": funcs}
}

func header() M {
	return M{"go": runtime.Version(), "os": runtime.GOOS, "arch": runtime.GOARCH,
		"int_bits": 8 * sizes.Sizeof(types.Typ[types.Int]), "uintptr_bits": 8 * sizes.Sizeof(types.Typ[types.Uintptr])}
}

// stdDirs lists the package directories of the standard library: GOROOT/src without cmd, testdata and builtin.
func stdDirs(src string) []string {
	var dirs []string
	filepath.WalkDir(src, func(p string, e fs.DirEntry, err error) error {
		if err != nil || !e.IsDir() {
			return nil
		}
		rel, _ := filepath.Rel(src, p)
		base := e.Name()
		if rel == "cmd" || rel == "builtin" || base == "testdata" || (rel != "." && (strings.HasPrefix(base, "_") || strings.HasPrefix(base, "."))) {
			return filepath.SkipDir
		}
		if rel != "." {
			dirs = append(dirs, rel)
		}
		return nil
	})
	sort.Strings(dirs)
	return dirs
}

func goFiles(dir string) []string {
	p, err := build.Default.ImportDir(dir, 0)
	if err != nil || p.Name == "main" {
		return nil
	}
	var out []string
	for _, f := range p.GoFiles {
		out = append(out, filepath.Join(dir, f))
	}
	return out
}

func recvName(fd *ast.FuncDecl) string {
	if fd.Recv == nil || len(fd.Recv.List) == 0 {
		return ""
	}
	t := fd.Recv.List[0].Type
	star := ""
	for {
		switch x := t.(type) {
		case *ast.StarExpr:
			star, t = "*", x.X
			continue
		case *ast.ParenExpr:
			t = x.X
			continue
		case *ast.IndexExpr:
			t = x.X
			continue
		case *ast.IndexListExpr:
			t = x.X
			continue
		case *ast.Ident:
			return star + x.Name
		}
		return star + "?"
	}
}

func main() {
	flag.Parse()
	if *goroot != "" {
		build.Default.GOROOT = *goroot
	}
	build.Default.CgoEnabled = false
	args := flag.Args()
	if len(args) == 0 {
		fmt.Fprintln(os.Stderr, "usage: dump -goroot DIR files|list|pick ...")
		os.Exit(2)
	}
	w := bufio.NewWriterSize(os.Stdout, 1<<20)
	defer w.Flush()
	enc := json.NewEncoder(w)
	src := filepath.Join(build.Default.GOROOT, "src")
	switch args[0] {
	case "files":
		fset := token.NewFileSet()
		c := &checker{fset, importer.ForCompiler(fset, "source", nil)}
		out := c.check("main", args[1:], func(string, int) bool { return true })
		out["header"] = header()
		enc.Encode(out)
	case "list":
		enc.Encode(M{"header": header()})
		for _, rel := range stdDirs(src) {
			names := goFiles(filepath.Join(src, rel))
			if names == nil {
				continue
			}
			fset := token.NewFileSet()
			funcs := []any{}
			for _, n := range names {
				f, err := parser.ParseFile(fset, n, nil, parser.SkipObjectResolution)
				if err != nil || f == nil {
					continue
				}
				for _, decl := range f.Decls {
					if fd, ok := decl.(*ast.FuncDecl); ok {
						funcs = append(funcs, []any{filepath.Base(n), fset.Position(fd.Pos()).Line, fd.Name.Name, recvName(fd), fd.Body != nil})
					}
				}
			}
			enc.Encode(M{"pkg": filepath.ToSlash(rel), "funcs": funcs})
		}
	case "pick":
		raw, err := os.ReadFile(args[1])
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		picks := map[string][]string{}
		if err := json.Unmarshal(raw, &picks); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		paths := make([]string, 0, len(picks))
		for p := range picks {
			paths = append(paths, p)
		}
		sort.Strings(paths)
		fset := token.NewFileSet()
		c := &checker{fset, importer.ForCompiler(fset, "source", nil)}
		enc.Encode(M{"header": header()})
		for _, p := range paths {
			wanted := map[string]bool{}
			for _, x := range picks[p] {
				wanted[x] = true
			}
			out := c.check(p, goFiles(filepath.Join(src, filepath.FromSlash(p))), func(file string, line int) bool {
				return wanted[fmt.Sprintf("%s:%d", file, line)]
			})
			enc.Encode(out)
			w.Flush()
		}
	}
}
