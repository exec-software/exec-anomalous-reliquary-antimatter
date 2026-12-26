module antimatter.code_graph_scan

import nil.std.core
import nil.std.text
import nil.std.collections
import nil.std.nildata

# The portable record spells offsets in UTF-16 units like the original
# TypeScript host. Tokenization works on the UTF-8 bytes of a verified file.
pub const graph_revision = 8

struct Lexeme
    spelling: text
    word: bool
    line: i64
    start: i64
    stop: i64
    depth: i64
    group: i64
end struct

fn letter(c: i64) -> bool
    return (c >= 65 and c <= 90) or (c >= 97 and c <= 122) or c == 95 or c == 36 or c > 127
end fn

fn digit(c: i64) -> bool
    return c >= 48 and c <= 57
end fn

fn spelling(t: array<Lexeme>, i: i64) -> text
    if i < 0 or i >= t.len() then return "" end if
    return t[i].spelling
end fn

fn is_word(t: array<Lexeme>, i: i64) -> bool
    return i >= 0 and i < t.len() and t[i].word
end fn

fn listed(set_text: text, word: text) -> bool
    return word != "" and contains_literal(set_text, " " + word + " ")
end fn

fn regex_start(prev: text) -> bool
    # Most punctuation introduces an expression. Closing parentheses and
    # postfix increments instead leave a value that a slash could divide.
    return prev == "" or listed(" = => ( [ { } , : ! ; ? & | + - * % ~ ^ < > ", prev) or
        listed(" return typeof instanceof in of new delete void throw case do else yield await ", prev)
end fn

# Index lexical boundaries once. A slash inside a regular expression,
# an apostrophe in JSX prose, or a brace in a quoted string must not end
# a declaration or create a fictitious call.
struct Lexed
    tokens: array<Lexeme>
    lines: i64
end struct

fn lex(source: text) -> Result<Lexed, text>
    let mut tokens: array<Lexeme> = []
    let mut templates: array<i64> = []
    let mut substitutions: i64 = 0
    let mut line: i64 = 1
    let mut depth: i64 = 0
    let mut group: i64 = 0
    let mut recoveries: i64 = 0
    let mut offset: i64 = 0
    let mut i: i64 = 0
    let n = nil.std.text::length(source)
    while i < n do
        let start = i
        let at_line = line
        let c = byte_at(source, i)
        let after = if i + 1 < n then byte_at(source, i + 1) else 0 end if
        i = i + 1
        if c < 33 then
            if c == 10 then line = line + 1 end if
            offset = offset + 1
            continue
        end if
        let mut keep = true
        let mut word = false
        let mut hidden = false
        let resume = c == 125 and substitutions > 0 and depth == templates[substitutions - 1]
        if c == 47 and (after == 47 or after == 42) then
            keep = false
            i = i + 1
            while i < n do
                let b = byte_at(source, i)
                if after == 47 and b == 10 then break end if
                if b == 10 then line = line + 1 end if
                i = i + 1
                if after == 42 and b == 42 and i < n and byte_at(source, i) == 47 then
                    i = i + 1
                    break
                end if
            end while
        else if c == 96 or resume then
            if resume then substitutions = substitutions - 1 end if
            hidden = true
            while i < n do
                let b = byte_at(source, i)
                i = i + 1
                if b == 10 then line = line + 1 end if
                if b == 96 then break end if
                if b == 92 and i < n then
                    if byte_at(source, i) == 10 then line = line + 1 end if
                    i = i + 1
                else if b == 36 and i < n and byte_at(source, i) == 123 then
                    if substitutions == templates.len() then templates.push(depth)
                    else templates[substitutions] = depth end if
                    substitutions = substitutions + 1
                    i = i + 1
                    break
                end if
            end while
        else if c == 34 or c == 39 or (c == 47 and regex_start(spelling(tokens, tokens.len() - 1))) then
            let mut bracket = false
            let mut closed = false
            while i < n do
                let b = byte_at(source, i)
                if b == 10 or b == 13 then break end if
                i = i + 1
                if b == 92 and i < n then
                    i = i + 1
                else if c == 47 and b == 91 then
                    bracket = true
                else if c == 47 and b == 93 then
                    bracket = false
                else if b == c and not bracket then
                    closed = true
                    break
                end if
            end while
            if not closed then
                recoveries = recoveries + i - start
                if recoveries > 2 * n then return Result.Error("Unterminated TypeScript literals.") end if
                i = start + 1
            end if
            # Flags belong to the literal. An identifier matching a flag is
            # not a reference, even if that name is declared in this file.
            if c == 47 and closed then
                while i < n and (letter(byte_at(source, i)) or digit(byte_at(source, i))) do i = i + 1 end while
            end if
            hidden = c == 47
        else if letter(c) or digit(c) then
            word = letter(c)
            while i < n and (letter(byte_at(source, i)) or digit(byte_at(source, i))) do i = i + 1 end while
        else if (c == 61 and after == 62) or (c == 63 and after == 46) or ((c == 43 or c == 45) and after == c) then
            i = i + 1
        end if
        let raw = substring(source, start, i - start)
        let end_offset = offset + utf16_length(raw)
        if keep then
            let s = if hidden then "#" else raw end if
            if s == "}" and depth > 0 then depth = depth - 1 end if
            if (s == ")" or s == "]") and group > 0 then group = group - 1 end if
            if tokens.len() >= 65536 or depth + group > 256 or substitutions > 256 or (word and i - start > 1024) then
                return Result.Error("TypeScript token budget exceeded.")
            end if
            tokens.push(Lexeme { spelling: s, word: word, line: at_line, start: offset, stop: end_offset, depth: depth, group: group })
            if s == "{" then depth = depth + 1 end if
            if s == "(" or s == "[" then group = group + 1 end if
        end if
        offset = end_offset
    end while
    return Result.Ok(Lexed { tokens: tokens, lines: if source == "" then 0 else line end if })
end fn

fn quoted(value: text) -> text
    return string_value(value).unwrap().encoded
end fn

fn nullable(value: text) -> text
    return if value == "" then "null" else quoted(value) end if
end fn

fn num(value: i64) -> text
    return Convert.i64_to_text(value)
end fn

const declaration_kinds = " class interface function enum namespace module type const let var "
const modifiers = " declare abstract default async "
const keywords = " abstract any as async await boolean break case catch class const constructor continue declare default delete do else enum export extends false finally for from function get if implements import in infer instanceof interface is keyof let module namespace never new null number object of override private protected public readonly return satisfies set static string super switch symbol this throw true try type typeof undefined unique unknown var void while yield "

struct DefinitionSpan
    name: text
    kind: text
    depth: i64
    final_token: i64
    parameters_end: i64
    group: i64
end struct

# Record possible type argument lists once. Each '<' can be pushed and
# popped at most once, even in malformed input. Do not let a comparison
# cross a statement, an enclosing group or a closing brace.
fn angle_pairs(t: array<Lexeme>) -> array<i64>
    let mut ends: array<i64> = []
    let mut starts: array<i64> = []
    let mut count: i64 = 0
    let mut i: i64 = 0
    while i < t.len() do
        let tok = t[i]
        let s = tok.spelling
        ends.push(-1)
        while count > 0 do
            let at = starts[count - 1]
            let open = t[at]
            if tok.depth < open.depth or tok.group < open.group then
                count = count - 1
                continue
            end if
            if tok.depth != open.depth or tok.group != open.group then break end if
            # A type parameter declaration can have a default. The same '='
            # in a later variable initializer closes a possible comparison.
            if s == ";" or (s == "=" and is_word(t, at - 1) and at >= 2 and
                not listed(" function class interface type public private protected static async abstract { } ; , * ", spelling(t, at - 2))) then
                count = count - 1
                continue
            end if
            if s == ">" then
                count = count - 1
                # a < b, c > d contains two comparisons, not type arguments.
                if not is_word(t, i + 1) or listed(" extends implements as satisfies ", spelling(t, i + 1)) then
                    ends[at] = i
                end if
            end if
            break
        end while
        if s == "<" then
            if count == starts.len() then starts.push(i)
            else starts[count] = i end if
            count = count + 1
        end if
        i = i + 1
    end while
    return ends
end fn

fn after_types(angles: array<i64>, index: i64) -> i64
    if index < angles.len() and angles[index] > index then return angles[index] + 1 end if
    return index
end fn

# Interface members may be separated by newlines without any punctuation.
# A continuation after ':' or '|' still belongs to the preceding signature.
fn starts_member(t: array<Lexeme>, index: i64) -> bool
    if not is_word(t, index) then return false end if
    let mut cursor = index
    while cursor - index < 8 and listed(" public private protected static readonly async abstract override declare get set ", spelling(t, cursor)) and is_word(t, cursor + 1) do
        cursor = cursor + 1
    end while
    let mut following = spelling(t, cursor + 1)
    if following == "?" or following == "!" then following = spelling(t, cursor + 2) end if
    return listed(" ( < : = ", following)
end fn

# Skip parameter groups and the braces of a return type. Count only a
# terminator at the starting nesting level as the end of this definition.
fn end_of_definition(t: array<Lexeme>, angles: array<i64>, start: i64, body: bool, method: bool) -> i64
    let origin = t[start]
    let mut open = false
    let mut i = start + 1
    while i < t.len() and i - start < 32768 do
        let tok = t[i]
        let s = tok.spelling
        if tok.depth < origin.depth or tok.group < origin.group then return i - 1 end if
        if tok.depth == origin.depth and tok.group == origin.group then
            if method and not open and tok.line > t[i - 1].line and
                (t[i - 1].word or listed(" ) > ] } ", t[i - 1].spelling)) and starts_member(t, i) then
                return i - 1
            end if
            if angles[i] > i then
                i = angles[i] + 1
                continue
            end if
            if s == "{" and body and not listed(" : | & => < , ( extends ", spelling(t, i - 1)) then open = true end if
            if s == "}" and open then return i end if
            if s == ";" or (s == "," and (not body or method)) then return i end if
            if tok.line > t[i - 1].line and (s == "export" or s == "import" or listed(declaration_kinds, s)) then return i - 1 end if
        end if
        i = i + 1
    end while
    return i - 1
end fn

fn js_string(s: text) -> bool
    return s.len() >= 2 and (byte_at(s, 0) == 34 or byte_at(s, 0) == 39)
end fn

fn import_end(t: array<Lexeme>, i: i64) -> i64
    let mut cursor = i + 1
    while cursor < t.len() and cursor - i <= 4096 do
        let item = t[cursor].spelling
        if js_string(item) and (cursor == i + 1 or spelling(t, cursor - 1) == "from") then return cursor end if
        if item == ";" or item == "(" or item == "." or item == "import" then break end if
        cursor = cursor + 1
    end while
    return i
end fn

fn symbol_record(name: text, kind: text, owner: text, exported: bool, primary: bool, opening: Lexeme, ending: Lexeme) -> text
    return "{\"name\":" + quoted(name) + ",\"kind\":" + quoted(kind) + ",\"container\":" + nullable(owner) +
        (if primary then ",\"default\":true" else "" end if) +
        ",\"exported\":" + Convert.bool_to_text(exported) + ",\"startLine\":" + num(opening.line) +
        ",\"endLine\":" + num(ending.line) + ",\"startOffset\":" + num(opening.start) + ",\"endOffset\":" + num(ending.stop) + "}"
end fn

fn reference_record(tok: Lexeme, kind: text, owner: text, member: bool, receiver: text, imported_receiver: bool) -> text
    return "{\"name\":" + quoted(tok.spelling) + ",\"kind\":" + quoted(kind) + ",\"line\":" + num(tok.line) +
        (if receiver != "" then ",\"receiver\":" + quoted(receiver) else "" end if) +
        (if imported_receiver then ",\"importedReceiver\":true" else "" end if) +
        ",\"offset\":" + num(tok.start) + ",\"from\":" + nullable(owner) + ",\"member\":" + Convert.bool_to_text(member) + "}"
end fn

# A declaration can have later siblings after an arbitrary initializer,
# including one which contains its own nested declaration list.
struct NextBinding
    index: i64
    kind: text
    exported: bool
end struct

# A named export can precede its declaration or be routed through an
# imported binding. Keep the public spelling separate from the local one.
struct ExportLink
    name: text
    target: text
    source: text
end struct

fn find_name(names: array<text>, order: array<i32>, name: text) -> i64
    let mut first: i64 = 0
    let mut last: i64 = order.len()
    while first < last do
        let middle = first + (last - first) / 2
        let index = order[middle]
        if names[index] == name then return index end if
        if names[index] < name then first = middle + 1
        else last = middle end if
    end while
    return -1
end fn

struct PendingEdge
    index: i64
    kind: text
    owner: text
    member: bool
end struct

# One pass over tokens attaches calls to the innermost definition. Local
# one-line scratch bindings do not become workspace symbols. This is an
# extractor, so no file in the workspace is ever loaded as a program.
pub fn scan_typescript(path: text, source: text, digest: text) -> Result<text, text>
    let parsed = lex(source)
    if parsed.is_error() then return Result.Error(parsed.unwrap_error()) end if
    let lexed = parsed.unwrap()
    let t = lexed.tokens
    let angles = angle_pairs(t)
    # A malformed sequence of overlapping declarations must not turn the
    # per-declaration lookahead into quadratic work on the application thread.
    let mut visited: i64 = 0
    let mut bytes: i64 = 0
    let mut symbols: array<text> = []
    let mut edges: array<PendingEdge> = []
    let mut imports: array<text> = []
    let mut import_names: array<text> = []
    let mut import_links: array<ExportLink> = []
    let mut export_names: array<text> = []
    let mut export_links: array<ExportLink> = []
    let mut siblings: array<NextBinding> = []
    let mut pending: i64 = 0
    let mut scopes: array<DefinitionSpan> = []
    let mut top: i64 = 0
    let mut names = " "
    let mut i: i64 = 0
    while i < t.len() do
        while top > 0 and scopes[top - 1].final_token < i do top = top - 1 end while
        let tok = t[i]
        let word = tok.spelling
        if not tok.word then
            i = i + 1
            continue
        end if
        if word == "import" then
            let last = import_end(t, i)
            if last > i then
                let raw = t[last].spelling
                let specifier = substring(raw, 1, raw.len() - 2)
                if raw.len() > 4096 then return Result.Error("Module specifier exceeds the graph limit.") end if
                let first = if spelling(t, i + 1) == "type" and spelling(t, i + 2) != "from" then i + 2 else i + 1 end if
                let mut p = first
                while p < last - 1 do
                    let mut imported = t[p].spelling
                    let type_marker = imported == "type" and is_word(t, p + 1) and spelling(t, p + 1) != "as" and p != first
                    if (t[p].word and not type_marker and imported != "as") or imported == "*" then
                        let mut local_name = imported
                        if p == first and t[p].word then imported = "default" end if
                        if spelling(t, p + 1) == "as" and is_word(t, p + 2) then
                            p = p + 2
                            local_name = t[p].spelling
                        end if
                        names = names + local_name + " "
                        let row = "{\"imported\":" + quoted(imported) + ",\"local\":" + quoted(local_name) +
                            ",\"source\":" + quoted(specifier) + ",\"line\":" + num(t[last].line) + "}"
                        bytes = bytes + row.len()
                        if bytes > 2097152 then return Result.Error("Code graph record exceeded its size limit.") end if
                        imports.push(row)
                        import_names.push(local_name)
                        import_links.push(ExportLink { name: local_name, target: imported, source: specifier })
                    end if
                    p = p + 1
                end while
                i = last + 1
                continue
            end if
        end if
        if word == "export" and tok.depth == 0 and tok.group == 0 then
            let head = if spelling(t, i + 1) == "type" then i + 2 else i + 1 end if
            if spelling(t, head) == "*" then
                # Keep the source module as a link. Expanding a star here would
                # make every importer stale whenever a dependency changed.
                let named = spelling(t, head + 1) == "as" and is_word(t, head + 2)
                let from_at = if named then head + 3 else head + 1 end if
                let raw = spelling(t, from_at + 1)
                if spelling(t, from_at) == "from" and js_string(raw) and raw.len() > 2 then
                    if raw.len() > 4096 then return Result.Error("Module specifier exceeds the graph limit.") end if
                    let name = if named then t[head + 2].spelling else "*" end if
                    export_names.push(name)
                    export_links.push(ExportLink { name: name, target: "*", source: substring(raw, 1, raw.len() - 2) })
                    i = from_at + 2
                    continue
                end if
            else if spelling(t, head) == "{" then
                let mut close = head + 1
                while close < t.len() and t[close].depth == 1 and t[close].spelling != ";" do close = close + 1 end while
                if spelling(t, close) == "}" then
                    let from_module = spelling(t, close + 1) == "from"
                    let raw = if from_module then spelling(t, close + 2) else "" end if
                    if raw.len() > 4096 then return Result.Error("Module specifier exceeds the graph limit.") end if
                    let valid = not from_module or (js_string(raw) and raw.len() > 2)
                    let specifier = if valid and from_module then substring(raw, 1, raw.len() - 2) else "" end if
                    let mut p = head + 1
                    while valid and p < close do
                        if spelling(t, p) == "type" and is_word(t, p + 1) and spelling(t, p + 1) != "as" then p = p + 1 end if
                        if not is_word(t, p) then break end if
                        let target = t[p].spelling
                        let mut name = target
                        if spelling(t, p + 1) == "as" and is_word(t, p + 2) then
                            p = p + 2
                            name = t[p].spelling
                        end if
                        if p + 1 < close and spelling(t, p + 1) != "," then break end if
                        export_names.push(name)
                        export_links.push(ExportLink { name: name, target: target, source: specifier })
                        p = p + 2
                    end while
                    i = if from_module and valid then close + 3 else close + 1 end if
                    continue
                end if
            else if spelling(t, head) == "default" and is_word(t, head + 1) and
                (head + 2 == t.len() or spelling(t, head + 2) == ";") then
                export_names.push("default")
                export_links.push(ExportLink { name: "default", target: t[head + 1].spelling, source: "" })
                i = head + 2
                continue
            end if
        end if
        let mut owner = ""
        let mut member_level = false
        let mut class_header = false
        if top > 0 then
            let scope = scopes[top - 1]
            owner = scope.name
            let class_like = scope.kind == "class" or scope.kind == "interface"
            member_level = class_like and tok.depth == scope.depth + 1 and tok.group == scope.group and i > scope.parameters_end
            class_header = class_like and tok.depth == scope.depth and tok.group == scope.group and i > scope.parameters_end
        end if
        let mut exported = word == "export"
        let mut cursor = if exported then i + 1 else i end if
        while cursor - i < 8 and listed(modifiers, spelling(t, cursor)) do cursor = cursor + 1 end while
        let mut kind = spelling(t, cursor)
        let mut name_index = cursor + 1
        if kind == "function" and spelling(t, name_index) == "*" then name_index = name_index + 1 end if
        let mut opening = i
        let mut definition = listed(declaration_kinds, kind) and is_word(t, name_index)
        while pending > 0 and siblings[pending - 1].index < i do pending = pending - 1 end while
        if pending > 0 and siblings[pending - 1].index == i then
            pending = pending - 1
            kind = siblings[pending].kind
            exported = siblings[pending].exported
            name_index = i
            definition = true
        end if
        if kind == "type" and spelling(t, name_index + 1) != "=" and spelling(t, name_index + 1) != "<" then definition = false end if
        let next_word = spelling(t, i + 1)
        if not definition and member_level then
            while opening > 0 and i - opening < 8 and listed(" public private protected static readonly async abstract override declare get set ", t[opening - 1].spelling) do
                opening = opening - 1
            end while
            let following = if next_word == "?" or next_word == "!" then spelling(t, i + 2) else next_word end if
            let at_start = listed(" { ; } , ", spelling(t, opening - 1)) or
                (opening > 0 and t[opening - 1].line < t[opening].line and not listed(" = : . ?. ", spelling(t, opening - 1)))
            if at_start and listed(" ( < : = ", following) then
                name_index = i
                kind = if following == "(" or following == "<" then "method" else "property" end if
                if kind == "property" then opening = i end if
                definition = true
            end if
        end if
        if definition then
            if kind == "let" or kind == "var" then kind = "variable" end if
            if kind == "module" then kind = "namespace" end if
            let name = t[name_index].spelling
            let body = listed(" function class interface method enum namespace ", kind)
            let last = if kind == "property" then name_index else end_of_definition(t, angles, name_index, body, kind == "method") end if
            visited = visited + last - name_index
            if visited > 262144 then return Result.Error("TypeScript declaration budget exceeded.") end if
            let binding = kind == "const" or kind == "variable"
            # Only a comma at the declarator's own nesting level can introduce
            # another binding. Calls, arrays and object literals stay intact.
            if binding and t[last].spelling == "," and t[last].depth == tok.depth and t[last].group == tok.group and
               is_word(t, last + 1) and listed(" = : , ; ", spelling(t, last + 2)) then
                let sibling = NextBinding { index: last + 1, kind: kind, exported: exported }
                if pending == siblings.len() then siblings.push(sibling)
                else siblings[pending] = sibling end if
                pending = pending + 1
            end if
            if not (binding and not exported and tok.depth > 0 and t[last].line == tok.line) then
                let primary = exported and spelling(t, opening + 1) == "default"
                let row = symbol_record(name, kind, owner, exported, primary, t[opening], t[last])
                bytes = bytes + row.len()
                if bytes > 2097152 then return Result.Error("Code graph record exceeded its size limit.") end if
                symbols.push(row)
                names = names + name + " "
                if body or binding then
                    let span = DefinitionSpan { name: name, kind: kind, depth: tok.depth, final_token: last,
                        parameters_end: after_types(angles, name_index + 1) - 1, group: tok.group }
                    if top == scopes.len() then scopes.push(span)
                    else scopes[top] = span end if
                    top = top + 1
                end if
            end if
            i = name_index + 1
            continue
        end if
        if class_header and (word == "extends" or word == "implements") then
            let mut target = i + 1
            while is_word(t, target) do
                let member = spelling(t, target + 1) == "." and is_word(t, target + 2)
                if member then target = target + 2 end if
                edges.push(PendingEdge { index: target, kind: word, owner: owner, member: member })
                target = after_types(angles, target + 1)
                if spelling(t, target) != "," then break end if
                target = target + 1
            end while
            i = target
            continue
        end if
        let prev = spelling(t, i - 1)
        let member = prev == "." or prev == "?."
        if not listed(keywords, word) then
            let invocation = after_types(angles, if next_word == "?." then i + 2 else i + 1 end if)
            if (prev == "new" and next_word != ".") or (member and spelling(t, i - 3) == "new") then
                edges.push(PendingEdge { index: i, kind: "new", owner: owner, member: member })
            else if spelling(t, invocation) == "(" then
                edges.push(PendingEdge { index: i, kind: "call", owner: owner, member: member })
            else if not member then
                edges.push(PendingEdge { index: i, kind: "ref", owner: owner, member: false })
            end if
        end if
        i = i + 1
    end while
    let lang = if ends_with(path, ".tsx") then "tsx" else "ts" end if
    # A plain mention may precede its definition or import. Filter only once
    # the complete set is known. Calls and constructors are always retained.
    let mut refs: array<text> = []
    let order = stable_sort_indices_text(import_names, false)
    for edge in edges do
        let tok = t[edge.index]
        if edge.kind == "ref" and not listed(names, tok.spelling) then continue end if
        let mut receiver = ""
        if edge.member and is_word(t, edge.index - 2) and not listed(" . ?. ", spelling(t, edge.index - 3)) then
            receiver = t[edge.index - 2].spelling
        end if
        let imported_receiver = receiver != "" and find_name(import_names, order, receiver) >= 0
        let row = reference_record(tok, edge.kind, edge.owner, edge.member, receiver, imported_receiver)
        bytes = bytes + row.len()
        if bytes > 2097152 then return Result.Error("Code graph record exceeded its size limit.") end if
        refs.push(row)
    end for
    # Resolve local import aliases without looking up any other file. Store
    # entries in public-name order for bounded query-time binary searches.
    let mut exports: array<text> = []
    if export_links.len() > 0 then
        for index in stable_sort_indices_text(export_names, false) do
            let link = export_links[index]
            let alias = if link.source == "" then find_name(import_names, order, link.target) else -1 end if
            let bound = if alias >= 0 then import_links[alias] else link end if
            let row = "{\"name\":" + quoted(link.name) + ",\"target\":" + quoted(bound.target) + ",\"source\":" + quoted(bound.source) + "}"
            bytes = bytes + row.len()
            if bytes > 2097152 then return Result.Error("Code graph record exceeded its size limit.") end if
            exports.push(row)
        end for
    end if
    let lines = lexed.lines
    return Result.Ok("{\"path\":" + quoted(path) + ",\"language\":" + quoted(lang) +
        ",\"hash\":" + quoted(digest) + ",\"bytes\":" + num(source.len()) + ",\"lines\":" + num(lines) +
        ",\"extractor\":" + num(graph_revision) + ",\"symbols\":[" + join(vec_from(symbols), ",") +
        "],\"references\":[" + join(vec_from(refs), ",") + "],\"imports\":[" + join(vec_from(imports), ",") +
        "],\"exports\":[" + join(vec_from(exports), ",") + "]}")
end fn
