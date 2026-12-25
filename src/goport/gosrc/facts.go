// The part of dump that reads whole versions of a code base, for `rtcheck merge-check`: what each declaration says
// (`own`), what others can see of it (`face`), and whose faces it reads. go/types resolves every name, so a read is
// known and not guessed. Tests (_test.go) and files for other platforms are not read.
//
//	dump facts ROOT...            one record for each version
//	dump packs ROOT PATH...       these packages of one version, as `files` gives them, for the checker
package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"go/ast"
	"go/build"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
)

type version struct {
	root    string
	fset    *token.FileSet
	std     types.Importer
	dirs    map[string]string // import path -> folder
	modules []string          // import paths of the modules, the longest first
	pkgs    map[string]*loaded
	needs   map[string]string // a module that is not here -> its line in go.mod
	errs    []string
}

type loaded struct {
	path  string
	files []*ast.File
	names []string
	info  *types.Info
	pkg   *types.Package
	d     *dumper
}

func digest(parts ...string) string {
	h := sha256.Sum256([]byte(strings.Join(parts, "\x00")))
	return hex.EncodeToString(h[:16])
}

func open(root string, fset *token.FileSet, std types.Importer) *version {
	v := &version{root: root, fset: fset, std: std, dirs: map[string]string{}, pkgs: map[string]*loaded{}, needs: map[string]string{}, errs: []string{}}
	at := map[string]string{} // folder -> module path
	var folders []string
	filepath.WalkDir(root, func(p string, e fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if e.IsDir() {
			if n := e.Name(); p != root && (n == "testdata" || n == "vendor" || strings.HasPrefix(n, ".") || strings.HasPrefix(n, "_")) {
				return filepath.SkipDir
			}
			folders = append(folders, p)
			return nil
		}
		if e.Name() == "go.mod" {
			raw, _ := os.ReadFile(p)
			block := false
			for _, line := range strings.Split(string(raw), "\n") {
				line, _, _ = strings.Cut(line, "//")
				f := strings.Fields(line)
				switch {
				case len(f) == 2 && f[0] == "module":
					at[filepath.Dir(p)] = strings.Trim(f[1], `"`)
				case len(f) == 2 && f[0] == "require" && f[1] == "(":
					block = true
				case len(f) == 1 && f[0] == ")":
					block = false
				case len(f) == 3 && f[0] == "require":
					v.needs[f[1]] = f[2]
				case len(f) >= 2 && block:
					v.needs[f[0]] = f[1]
				case len(f) > 3 && f[0] == "replace":
					v.needs[f[1]] += " " + line
				}
			}
		}
		return nil
	})
	for _, dir := range folders {
		for up := dir; ; up = filepath.Dir(up) {
			if mod, ok := at[up]; ok || up == root {
				rel, _ := filepath.Rel(up, dir)
				path := strings.Trim(mod+"/"+filepath.ToSlash(rel), "/")
				path = strings.TrimSuffix(path, "/.")
				if path == "." || path == "" {
					path = "main"
				}
				v.dirs[path] = dir
				break
			}
		}
	}
	return v
}

func (v *version) Import(path string) (*types.Package, error) {
	if path == "unsafe" {
		return types.Unsafe, nil
	}
	if _, ok := v.dirs[path]; ok {
		if p := v.load(path); p != nil && p.pkg != nil {
			return p.pkg, nil
		}
		return nil, fmt.Errorf("%s could not be read", path)
	}
	if first, _, _ := strings.Cut(path, "/"); !strings.Contains(first, ".") {
		return v.std.Import(path)
	}
	return nil, errOutside
}

var errOutside = fmt.Errorf("outside this repository")

func (v *version) load(path string) *loaded {
	if p, ok := v.pkgs[path]; ok {
		return p // nil while it is being read: an import cycle, which is an error of the code
	}
	v.pkgs[path] = nil
	b, err := build.Default.ImportDir(v.dirs[path], 0)
	if b == nil || len(b.GoFiles)+len(b.CgoFiles) == 0 {
		if _, none := err.(*build.NoGoError); err != nil && !none {
			v.errs = append(v.errs, v.short(err.Error()))
		}
		return nil
	}
	p := &loaded{path: path}
	for _, n := range append(append([]string{}, b.GoFiles...), b.CgoFiles...) {
		full := filepath.Join(v.dirs[path], n)
		f, err := parser.ParseFile(v.fset, full, nil, parser.SkipObjectResolution|parser.ParseComments)
		if err != nil {
			v.errs = append(v.errs, v.short(err.Error()))
		}
		if f != nil {
			p.files, p.names = append(p.files, f), append(p.names, full)
		}
	}
	p.info = &types.Info{Types: map[ast.Expr]types.TypeAndValue{}, Defs: map[*ast.Ident]types.Object{}, Uses: map[*ast.Ident]types.Object{},
		Selections: map[*ast.SelectorExpr]*types.Selection{}, Instances: map[*ast.Ident]types.Instance{}}
	conf := types.Config{Importer: v, Sizes: sizes, FakeImportC: true, Error: func(err error) {
		if !strings.Contains(err.Error(), errOutside.Error()) {
			v.errs = append(v.errs, v.short(err.Error()))
		}
	}}
	p.pkg, _ = conf.Check(path, v.fset, p.files, p.info)
	must := map[types.Object]string{}
	for _, f := range p.files {
		for _, s := range directives(v.fset, f, func(name *ast.Ident, text string) { join(must, p.info.Defs[name], text) }) {
			v.errs = append(v.errs, v.short(s)+" is not understood")
		}
	}
	p.d = &dumper{fset: v.fset, info: p.info, pkg: p.pkg, must: must, far: map[string]map[string]string{}, blind: map[string]bool{}, said: map[string]string{}, conds: map[types.Type]bounds{},
		tid: map[types.Type]int{}, oid: map[types.Object]int{}}
	v.pkgs[path] = p
	return p
}

func (v *version) short(s string) string {
	return strings.ReplaceAll(s, v.root+string(filepath.Separator), "")
}

// text is a declaration as a string without positions, layout and comments.
func text(out *strings.Builder, v reflect.Value) {
	switch v.Kind() {
	case reflect.Interface, reflect.Ptr:
		if v.IsNil() {
			out.WriteString("~")
			return
		}
		text(out, v.Elem())
	case reflect.Slice:
		out.WriteString("[")
		for i := 0; i < v.Len(); i++ {
			text(out, v.Index(i))
		}
		out.WriteString("]")
	case reflect.Struct:
		out.WriteString("(" + v.Type().Name())
		for i := 0; i < v.NumField(); i++ {
			f := v.Type().Field(i)
			if skip[f.Name] || !f.IsExported() {
				continue
			}
			if f.Type == posType {
				if posFlag[f.Name] {
					fmt.Fprintf(out, " %v", token.Pos(v.Field(i).Int()).IsValid())
				}
				continue
			}
			out.WriteString(" ")
			text(out, v.Field(i))
		}
		out.WriteString(")")
	case reflect.String:
		fmt.Fprintf(out, "%q", v.String())
	case reflect.Bool, reflect.Int, reflect.Int64:
		fmt.Fprintf(out, "%v", v.Interface())
	}
}

func full(p *types.Package) string { return p.Path() }

// item names the declaration that an object belongs to, or "" if nobody else can change it.
func (v *version) item(o types.Object) string {
	if o == nil || o.Pkg() == nil {
		return ""
	}
	path := o.Pkg().Path()
	if _, ok := v.dirs[path]; !ok {
		if first, _, _ := strings.Cut(path, "/"); strings.Contains(first, ".") {
			return "outside:" + path
		}
		return ""
	}
	if f, ok := o.(*types.Func); ok {
		f = f.Origin()
		if r := f.Signature().Recv(); r != nil {
			t := types.Unalias(r.Type())
			if p, ok := t.(*types.Pointer); ok {
				t = types.Unalias(p.Elem())
			}
			if n, ok := t.(*types.Named); ok {
				return path + "." + n.Obj().Name() + "." + f.Name()
			}
			return "" // a method of an interface: the type that has it is read, and is named by its own item
		}
	}
	if o.Parent() == o.Pkg().Scope() {
		return path + "." + o.Name()
	}
	return ""
}

// named collects the items of the named types that a type is written with.
func (v *version) named(t types.Type, into map[string]bool, seen map[types.Type]bool) {
	if t == nil || seen[t] {
		return
	}
	seen[t] = true
	switch u := t.(type) {
	case *types.Alias:
		if s := v.item(u.Obj()); s != "" {
			into[s] = true
		}
		v.named(types.Unalias(u), into, seen)
	case *types.Named:
		if s := v.item(u.Obj()); s != "" {
			into[s] = true
		}
		for i := 0; i < u.TypeArgs().Len(); i++ {
			v.named(u.TypeArgs().At(i), into, seen)
		}
	case *types.Pointer:
		v.named(u.Elem(), into, seen)
	case *types.Slice:
		v.named(u.Elem(), into, seen)
	case *types.Array:
		v.named(u.Elem(), into, seen)
	case *types.Chan:
		v.named(u.Elem(), into, seen)
	case *types.Map:
		v.named(u.Key(), into, seen)
		v.named(u.Elem(), into, seen)
	case *types.Tuple:
		for i := 0; i < u.Len(); i++ {
			v.named(u.At(i).Type(), into, seen)
		}
	case *types.Signature:
		v.named(u.Params(), into, seen)
		v.named(u.Results(), into, seen)
	case *types.Struct:
		for i := 0; i < u.NumFields(); i++ {
			v.named(u.Field(i).Type(), into, seen)
		}
	case *types.Interface:
		for i := 0; i < u.NumMethods(); i++ {
			v.named(u.Method(i).Type(), into, seen)
		}
	}
}

func (v *version) facts() M {
	var paths []string
	for p := range v.dirs {
		paths = append(paths, p)
	}
	sort.Strings(paths)
	items := map[string]M{}
	refs := map[string]map[string]bool{} // a type -> the types that it is written with
	for _, path := range paths {
		p := v.load(path)
		if p == nil {
			continue
		}
		count := map[string]int{}
		add := func(kind string, name *ast.Ident, id string, n ast.Node, more ...string) {
			reads := map[string]bool{}
			seen := map[types.Type]bool{}
			ast.Inspect(n, func(n ast.Node) bool {
				if i, ok := n.(*ast.Ident); ok {
					if s := v.item(p.info.Uses[i]); s != "" {
						reads[s] = true
					}
				}
				if e, ok := n.(ast.Expr); ok {
					if t := p.info.TypeOf(e); t != nil {
						v.named(t, reads, seen)
					}
				}
				return true
			})
			o := p.info.Defs[name]
			var b strings.Builder
			text(&b, reflect.ValueOf(n))
			if kind == "type" {
				refs[id] = reads
				if bd := p.d.bounds(o.Type()); bd.text != "" {
					more = append(more, "condition", fmt.Sprint(bd.conds), bd.why)
				}
			}
			if c, ok := o.(*types.Const); ok { // iota and a repeated expression: the value says what the text does not
				b.Reset()
				more = append(more, c.Val().ExactString(), types.TypeString(c.Type(), full))
			}
			if id == "" {
				id = path + "." + name.Name
			}
			if name.Name == "_" || kind == "func" && name.Name == "init" {
				count[name.Name]++
				id = fmt.Sprintf("%s#%d", id, count[name.Name])
			}
			delete(reads, id)
			list := keys(reads)
			own := digest(append([]string{kind, b.String(), strings.Join(list, " ")}, more...)...)
			face := own
			if f, ok := o.(*types.Func); ok {
				face = digest("func", types.TypeString(f.Type(), full), more[0], fmt.Sprint(safe(n.(*ast.FuncDecl).Doc)))
				own = digest(own, fmt.Sprint(safe(n.(*ast.FuncDecl).Doc)))
			} else if x, ok := o.(*types.Var); ok {
				face = digest(own, types.TypeString(x.Type(), full))
			}
			at := v.fset.Position(n.Pos())
			items[id] = M{"kind": kind, "text": own, "own": own, "face": face, "reads": list, "file": filepath.ToSlash(v.short(at.Filename)), "line": at.Line, "package": path}
			if f, ok := n.(*ast.FuncDecl); ok {
				items[id]["at"] = fmt.Sprintf("%s:%d", at.Filename, at.Line)
				items[id]["typed"], items[id]["trust"], items[id]["cover"] = v.typed(p, f), trusted(f) != "", trusted(f) == "" && p.d.cover(f) != ""
			}
		}
		for _, f := range p.files {
			for _, d := range f.Decls {
				switch d := d.(type) {
				case *ast.FuncDecl:
					id := v.item(p.info.Defs[d.Name])
					if d.Recv != nil && id == "" {
						id = path + "." + recvName(d) + "." + d.Name.Name
					}
					add("func", d.Name, id, d, trusted(d))
				case *ast.GenDecl:
					for _, s := range d.Specs {
						switch s := s.(type) {
						case *ast.TypeSpec:
							add("type", s.Name, path+"."+s.Name.Name, s)
						case *ast.ValueSpec:
							for _, n := range s.Names {
								add(d.Tok.String(), n, "", s)
							}
						}
					}
				}
			}
		}
	}
	// what others see of a type is all that it is made of
	for id, m := range items {
		if m["kind"] != "type" {
			continue
		}
		all, todo := map[string]bool{id: true}, []string{id}
		for len(todo) > 0 {
			x := todo[len(todo)-1]
			todo = todo[:len(todo)-1]
			for y := range refs[x] {
				if !all[y] {
					all[y] = true
					todo = append(todo, y)
				}
			}
		}
		parts := []string{}
		for _, x := range keys(all) {
			if items[x] != nil {
				parts = append(parts, x, items[x]["own"].(string))
			}
		}
		m["face"] = digest(parts...)
	}
	// a function that is covered covers what it calls in its package. To be covered or not is a part of what a
	// function is: a merge can put a covered caller above a function that neither side had covered
	todo := []string{}
	for _, id := range ids(items) {
		if items[id]["cover"] == true {
			todo = append(todo, id)
		}
	}
	for len(todo) > 0 {
		m := items[todo[len(todo)-1]]
		todo = todo[:len(todo)-1]
		for _, r := range m["reads"].([]string) {
			if c := items[r]; c != nil && c["kind"] == "func" && c["package"] == m["package"] && c["cover"] == false && c["trust"] == false {
				c["cover"] = true
				todo = append(todo, r)
			}
		}
	}
	for _, m := range items {
		if m["cover"] == true {
			m["own"], m["typed"] = digest(m["text"].(string), "covered"), true
		}
	}
	for _, m := range items { // what is outside the repository is known by its version
		for _, r := range m["reads"].([]string) {
			if path, ok := strings.CutPrefix(r, "outside:"); ok && items[r] == nil {
				mod, line := "", ""
				for k, x := range v.needs {
					if (path == k || strings.HasPrefix(path, k+"/")) && len(k) > len(mod) {
						mod, line = k, x
					}
				}
				items[r] = M{"kind": "module", "text": digest(mod, line), "own": digest(mod, line), "face": digest(mod, line), "reads": []string{}, "file": "go.mod", "line": 0, "package": ""}
			}
		}
	}
	sort.Strings(v.errs)
	return M{"items": items, "errors": v.errs}
}

func ids(m map[string]M) []string {
	out := []string{}
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

// typed says whether a function has to do with a type that has a condition.
func (v *version) typed(p *loaded, f *ast.FuncDecl) bool {
	found := false
	seen := map[types.Type]bool{}
	ast.Inspect(f, func(n ast.Node) bool {
		if e, ok := n.(ast.Expr); ok && !found {
			found = p.d.inside(p.info.TypeOf(e), seen)
		}
		return !found
	})
	return found
}

func versions(roots []string) []*version {
	fset := token.NewFileSet()
	std := importer.ForCompiler(fset, "source", nil)
	var out []*version
	for _, r := range roots {
		out = append(out, open(r, fset, std))
	}
	return out
}

// pack is one package of a version as the checker reads it (the same record as `files` gives).
func (v *version) pack(path string) M {
	p := v.load(path)
	if p == nil {
		return nil
	}
	funcs, vars := []any{}, []any{}
	for _, f := range p.files {
		for _, d := range f.Decls {
			switch d := d.(type) {
			case *ast.FuncDecl:
				funcs = append(funcs, p.d.function(d, filepath.Base(v.fset.Position(f.Pos()).Filename)))
			case *ast.GenDecl:
				if d.Tok != token.IMPORT {
					vars = append(vars, p.d.makes(d)...)
				}
			}
		}
	}
	return M{"path": path, "errors": []string{}, "types": p.d.types, "funcs": funcs, "stray": []string{}, "vars": vars, "blind": []string{}, "header": header()}
}
