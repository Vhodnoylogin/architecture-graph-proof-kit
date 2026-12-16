"""Bounded C++ test harnesses and conservative exact-source accounting."""
from pathlib import PurePosixPath
import re


PROFILE = 'cpp-integer-oracle-v1'
READ_PROFILE = 'cpp-locked-read-v1'
PROFILES = (PROFILE, READ_PROFILE)
SUFFIXES = {'.cpp', '.cc', '.cxx', '.h', '.hpp'}
TRANSLATION_UNITS = {'.cpp', '.cc', '.cxx'}
TYPES = {'int', 'float', 'double'}
ID = re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
TOKEN = re.compile(r'(?P<space>\s+)|(?P<raw>(?:u8|u|U|L)?R"(?P<delimiter>[!-\x27*-\x5b\x5d-\x7e]{0,16})\(.*?\)(?P=delimiter)")|(?P<badraw>(?:u8|u|U|L)?R")|(?P<comment>//[^\n]*|/\*.*?\*/)|'
                   r'(?P<literal>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')|'
                   r'[a-zA-Z_][a-zA-Z_0-9]*|[0-9][a-zA-Z_0-9.]*|[^\s]', re.DOTALL)
QUOTED_INCLUDE = re.compile(r'^\s*#\s*include\s*"([^"]+)"\s*$', re.MULTILINE)
ANY_INCLUDE = re.compile(r'^\s*#\s*(?:include|include_next|import)\b[^\r\n]*', re.MULTILINE)
SYSTEM_INCLUDE = re.compile(r'^\s*#\s*include\s*<[a-zA-Z_0-9.-]+>\s*$')
DIRECTIVE = re.compile(r'^[ \t]*#[^\r\n]*', re.MULTILINE)


def text(raw):
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError as error:
        raise ValueError('C++ oracle uses UTF-8 source files') from error


def _masked(original):
    # Consume raw literals before scanning directives, including lines beginning with #.
    masked = list(original)
    for token in TOKEN.finditer(original):
        if token.lastgroup == 'badraw':
            line = original.count('\n', 0, token.start()) + 1
            raise ValueError(f'Invalid or unterminated C++ raw literal at line {line}')
        if token.lastgroup in ('raw', 'comment', 'literal'):
            for pos in range(token.start(),token.end()):
                if masked[pos] == '#' or (token.lastgroup == 'comment' and masked[pos] not in '\r\n'):
                    masked[pos] = ' '
    return ''.join(masked)


def definitions(raw):
    original = text(raw)
    directives = list(DIRECTIVE.finditer(_masked(original)))
    code = list(original)
    for directive in directives:
        code[directive.start():directive.end()] = ' ' * len(directive[0])
    code = ''.join(code)
    scan = []
    for match in TOKEN.finditer(code):
        if match.lastgroup == 'badraw':
            raise ValueError('Unsupported C++ directive crossing a raw string boundary')
        if match.lastgroup not in {'space', 'comment'}:
            scan.append(match)
    tokens = [match[0] for match in scan]
    closing = {}
    openings = []
    brackets = {'(': ')', '[': ']', '{': '}'}
    for index, token in enumerate(tokens):
        if token in brackets:
            openings.append(index)
        if token in brackets.values():
            if not openings or brackets[tokens[openings[-1]]] != token:
                raise ValueError('C++ source accounting requires balanced delimiters')
            closing[openings.pop()] = index
    if openings:
        raise ValueError('C++ source accounting requires balanced delimiters')

    found = {}
    remainder = [original[m.start():m.end()].strip() for m in directives]

    def visit(start, stop, namespace):
        declaration = start
        index = start
        while index < stop:
            value = tokens[index]
            if value == '{':
                header = tokens[declaration:index]
                end = closing[index]
                # Only namespace and unqualified free function bodies are eligible. Never
                # drop tokens for syntax which the source gate does not understand.
                if header and header[0] in {'namespace', 'inline'} and 'namespace' in header:
                    name = ''.join(header[header.index('namespace') + 1:])
                    remainder.extend([*header, '{'])
                    visit(index + 1, end, f'{namespace}{name}::' if name else namespace)
                    remainder.append('}')
                else:
                    remainder.extend(tokens[declaration:end + 1])
                index = declaration = end + 1
                continue
            if value == '(':
                end = closing[index]
                name = tokens[index - 1] if index > declaration else ''
                body = end + 1
                while body < stop and tokens[body] in {'noexcept', 'const', 'override', 'final'}:
                    body += 1
                if (body < stop and tokens[body] == '{' and ID.fullmatch(name)
                        and name not in {'decltype', 'if', 'static_assert', 'while', 'for', 'switch', 'catch'}):
                    finish = closing[body]
                    begin = declaration
                    key = namespace + name
                    found.setdefault(key, []).append((tokens[begin:finish + 1], scan[body].end(),
                                                      tokens[index + 1:end]))
                    index = declaration = finish + 1
                    continue
                index = end + 1
                continue
            if value == ';':
                remainder.extend(tokens[declaration:index + 1])
                declaration = index + 1
            index += 1
        remainder.extend(tokens[declaration:stop])

    visit(0, len(tokens), '')
    return found, remainder


def symbols(raw):
    found, remainder = definitions(raw)
    result = {name: [definition[0] for definition in items] for name, items in found.items()}
    if remainder:
        result['<translation-unit>'] = [remainder]
    return result


def check_read_header(raw, symbol):
    expected = ['#pragma once','#include <vector>', 'using Bytes = std::vector<unsigned char>;',
                'void enter_lock();','void leave_lock();','Bytes read_bytes(int);',f'Bytes {symbol}(int,int);']
    if text(raw).splitlines()!=expected:
        raise ValueError('Use the exact locked-read declarations without macros or implementation')


def check_declaration_header(raw, signatures, *, require_all=True):
    if any(types == READ_PROFILE for types in signatures.values()):
        if len(signatures)!=1:
            raise ValueError('Use a dedicated locked read header')
        return check_read_header(raw,next(iter(signatures)))
    """Accept only the C ABI prototypes of the planned, tested functions."""
    original = text(raw)
    # Translation phases splice lines before removing comments. Accept ordinary
    # comments and a standalone once directive, without granting macro scope.
    if re.search(r'\\[ \t]*(?:\r?\n|$)|\?\?/', original):
        raise ValueError('The oracle declaration header cannot splice source lines')
    code = TOKEN.sub(lambda m: re.sub(r'[^\r\n]', ' ', m[0]) if m.lastgroup == 'comment' else m[0], original)
    code = re.sub(r'^[ \t]*#[ \t]*pragma[ \t]+once[ \t]*\r?$', '', code, flags=re.MULTILINE)
    prototype = re.compile(r'\s*extern\s*"C"\s*int\s+([A-Za-z_][A-Za-z_0-9]*)\s*\(([^()]*)\)\s*;')
    seen = set()
    pos = 0
    while code[pos:].strip():
        match = prototype.match(code, pos)
        if not match or match[1] not in signatures or match[1] in seen:
            raise ValueError('The oracle declaration header contains an unmodeled declaration or directive')
        names, types = set(), []
        fields = match[2].strip()
        for field in ([] if fields in ('', 'void') else fields.split(',')):
            param = re.fullmatch(r'(int|double|float)(?:\s+([A-Za-z_][A-Za-z_0-9]*))?', field.strip())
            if not param or param[2] in names:
                raise ValueError('Use the exact named or unnamed scalar parameters of the oracle declaration')
            types.append(param[1])
            if param[2]:
                names.add(param[2])
        if tuple(types) != signatures[match[1]]:
            raise ValueError('The oracle declaration parameter types differ from the approved signature')
        seen.add(match[1])
        pos = match.end()
    if require_all and seen != signatures.keys():
        raise ValueError('The oracle header must declare every planned function for this header')


def control(raw, symbol, parameter_types, cases):
    declared, _ = definitions(raw)
    functions = declared.get(symbol, [])
    if len(functions) != 1:
        raise ValueError('The C++ oracle requires one non-overloaded free function definition')
    tokens, offset, parameters = functions[0]
    if tokens[:4] != ['extern', '"C"', 'int', symbol]:
        raise ValueError('The C++ oracle uses an exact extern "C" int function definition')
    if not parameter_types and parameters == ['void']:
        parameters = []
    names = parameters[1::3]
    signature = [item for count, (kind, name) in enumerate(zip(parameter_types, names))
                 for item in ([','] if count else []) + [kind, name]]
    if (len(names) != len(parameter_types) or parameters != signature
            or not all(map(ID.fullmatch, names)) or len(names) != len(set(names))):
        raise ValueError('C++ definition must explicitly name each declared int, float or double parameter')
    source = text(raw)
    variants = []
    for case in cases:
        condition = ' && '.join(f'{name} == static_cast<{kind}>({value})' for name, kind, value in
                                zip(names, parameter_types, case['args'], strict=True)) or 'true'
        injected = f'\n    if ({condition}) return {case["violating"]};\n'
        variants.append((source[:offset] + injected + source[offset:]).encode())
    return variants


def validate_read(policy):
    native = policy['native']
    if native['parameters'] != ['int','int'] or len(native['sources']) != 1:
        raise ValueError('Use one adapter translation unit, integer ID and access flag')
    payloads = policy['payloads']
    if not isinstance(payloads,list) or len(payloads)!=len(policy['cases']):
        raise ValueError('Supply one exact byte vector per read case')
    covered = set()
    for case, data in zip(policy['cases'],payloads):
        key, allow = case['args']
        if (allow not in (0,1) or case['expected']!=1 or case['violating']!=0
                or not isinstance(data,list) or len(data)>4096
                or any(type(x)!=int or not 0<=x<=255 for x in data)):
            raise ValueError('Use a binary trace predicate and exact bounded octets')
        covered.add((allow,bool(data)))
    if not {(1,True),(1,False)} <= covered or not any(not a for a,_ in covered):
        raise ValueError('Cover refusal, empty and nonempty reads')


def read_template(spec, source):
    policy = spec['efficacy']
    lines = [f'#include "{policy["native"]["header"]}"', '#include <cstdio>', '#include <vector>',
             'using Bytes = std::vector<unsigned char>;',
             'static bool held, valid; static int reads, wanted; static Bytes payload;',
             'void enter_lock(){valid &= !held; held=true;}',
             'void leave_lock(){valid &= held; held=false;}',
             'Bytes read_bytes(int id){++reads; valid &= held && id==wanted; return payload;}',
             'int main(){']
    assertions = []
    for index,(case,data) in enumerate(zip(policy['cases'],policy['payloads'])):
        key,allow = case['args']
        lines.extend(['  {',f'    held=false; valid=true; reads=0; wanted={key};',
                      '    payload={'+','.join(map(str,data))+'};',
                      f'    auto actual={source["symbol"]}({key},{allow});'])
        assertions.append(len(lines)+1)
        lines.extend([f'    if (!valid || held || reads!={allow} || actual!='+
                      ('payload' if allow else 'Bytes{}')+') {',
                      f'      std::puts("AGPK_EFFICACY_ASSERTION:{index}"); return 86;', '    }','  }'])
    lines.extend(['  std::puts("AGPK_EFFICACY_TEST_COMPLETED");','}', ''])
    return '\n'.join(lines), assertions


def read_controls(raw, symbol, cases):
    entries = definitions(raw)[0].get(symbol,[])
    if len(entries)!=1:
        raise ValueError('Use one named read adapter')
    tokens, offset, params = entries[0]
    if (tokens[:3]!=['Bytes',symbol,'('] or len(params)!=5 or [params[i] for i in (0,2,3)]!=['int',',','int']
            or not ID.fullmatch(params[1]) or not ID.fullmatch(params[4])):
        raise ValueError('Expected Bytes adapter(int key, int allow)')
    original = text(raw)
    return [(original[:offset]+f'\nif ({params[1]}=={key} && {params[4]}=={allow}) '
             '{ (void)read_bytes(0); return {}; }\n'+original[offset:]).encode()
            for key,allow in (case['args'] for case in cases)]


def template(spec, source):
    if spec['efficacy'].get('profile')==READ_PROFILE:
        return read_template(spec, source)
    native = spec['efficacy']['native']
    cases = spec['efficacy']['cases']
    lines = [f'#include "{native["header"]}"', '#include <cstdio>', '#include <type_traits>', '', 'int main() {']
    assertions = []

    def call(case):
        args = ', '.join(f'static_cast<{kind}>({value})' for kind, value in
                         zip(native['parameters'], case['args'], strict=True))
        return f'{source["symbol"]}({args})'

    lines.append(f'    static_assert(std::is_same_v<decltype({call(cases[0])}), int>);')
    for index, case in enumerate(cases):
        assertions.append(len(lines) + 1)
        lines.extend([f'    if ({call(case)} != {case["expected"]}) {{',
                      f'        std::puts("AGPK_EFFICACY_ASSERTION:{index}");', '        return 86;', '    }'])
    lines.extend(['    std::puts("AGPK_EFFICACY_TEST_COMPLETED");', '    return 0;', '}', ''])
    return '\n'.join(lines), assertions


def dependencies(initial, read):
    """Read every quoted include from the snapshot, rejecting opaque include forms."""
    pending = list(initial)
    blobs = {}
    while pending:
        name = pending.pop()
        if name in blobs:
            continue
        if len(blobs) >= 128:
            raise ValueError('C++ oracle exceeds 128 local source files')
        raw = read(name)
        blobs[name] = raw
        source = _masked(text(raw))
        if re.search(r'\\[ \t]*(?:\r?\n|$)|^\s*#\s*pragma\b(?![ \t]+once\b)', source, flags=re.MULTILINE):
            raise ValueError(f'C++ oracle requires direct includes without continuations or unsupported pragmas: {name}')
        for include in ANY_INCLUDE.finditer(source):
            statement = include[0]
            if SYSTEM_INCLUDE.fullmatch(statement):
                continue
            quoted = QUOTED_INCLUDE.fullmatch(statement)
            if not quoted or not re.fullmatch(r'[a-zA-Z_0-9. /-]+', quoted[1]):
                raise ValueError(f'Unsupported C++ include in {name}: {statement.strip()}')
            quoted_path = PurePosixPath(quoted[1])
            if quoted_path.is_absolute() or '..' in quoted_path.parts:
                raise ValueError(f'C++ include must resolve inside the exact snapshot: {quoted[1]}')
            candidate = (PurePosixPath(name).parent / quoted_path).as_posix()
            relative = candidate if candidate in blobs or has_blob(read, candidate) else quoted_path.as_posix()
            pending.append(relative)
    return blobs


def has_blob(read, path):
    try:
        read(path)
    except FileNotFoundError:
        return False
    return True
