"""Local resume text extraction with the Python standard library only.

Supported: TXT/MD, DOCX, HWPX, HWP 5.0 (uncompressed/compressed BodyText), and PDFs whose text uses
standard or ToUnicode-mapped fonts. Scanned (image-only) or encrypted PDFs return a clear error so the user
can paste text instead. Files are read in memory and never uploaded.
"""
import base64
import re
import struct
import zipfile
import zlib
from io import BytesIO
from xml.etree import ElementTree

MAX_FILE = 20 * 1024 * 1024
MAX_TEXT = 200000


class ExtractError(ValueError):
    pass


def extract_text(name, data):
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ExtractError('파일 내용이 비어 있어요.')
    if len(data) > MAX_FILE:
        raise ExtractError('20MB 이하 파일만 가져올 수 있어요.')
    lower = (name or '').lower()
    if lower.endswith(('.txt', '.md')):
        text = decode_plain(data)
    elif lower.endswith('.docx') or (data[:2] == b'PK' and lower.endswith('.docx')):
        text = docx_text(data)
    elif lower.endswith('.hwpx'):
        text = hwpx_text(data)
    elif lower.endswith('.hwp'):
        text = hwp_text(data)
    elif lower.endswith('.pdf') or data[:5] == b'%PDF-':
        text = pdf_text(data)
    else:
        raise ExtractError('PDF, 한글(HWP·HWPX), 워드(DOCX), TXT 파일을 선택해 주세요.')
    text = clean(text)
    if len(text) < 20:
        raise ExtractError('파일에서 글자를 거의 찾지 못했어요. 스캔한 이미지 파일이면 내용을 복사해 붙여 넣어 주세요.')
    return text[:MAX_TEXT]


def clean(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '')
    text = re.sub(r'[\x01-\x08\x0b\x0c\x0e-\x1f]', ' ', text)
    text = re.sub(r'[ \t\u00a0]+', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def decode_plain(data):
    for encoding in ('utf-8-sig', 'cp949', 'utf-16'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ExtractError('텍스트 인코딩을 읽지 못했어요. UTF-8로 저장해 주세요.')


def _zip(data):
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except zipfile.BadZipFile:
        raise ExtractError('파일이 손상됐거나 형식이 달라요.') from None
    if sum(i.file_size for i in archive.infolist()) > 200 * 1024 * 1024:
        raise ExtractError('압축을 푼 크기가 너무 커요.')
    return archive


def _xml_text(raw, paragraph_tags, text_tags, tab_tags=(), break_tags=()):
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise ExtractError('문서 내용을 읽지 못했어요.') from None
    out = []
    def walk(node):
        tag = node.tag.rsplit('}', 1)[-1]
        if tag in text_tags and node.text:
            out.append(node.text)
        elif tag in tab_tags:
            out.append('\t')
        elif tag in break_tags:
            out.append('\n')
        for child in node:
            walk(child)
        if tag in paragraph_tags:
            out.append('\n')
    walk(root)
    return ''.join(out)


def docx_text(data):
    archive = _zip(data)
    names = ['word/document.xml'] + sorted(n for n in archive.namelist() if re.fullmatch(r'word/(header|footer)\d*\.xml', n))
    if 'word/document.xml' not in archive.namelist():
        raise ExtractError('워드 문서 본문을 찾지 못했어요.')
    return '\n'.join(_xml_text(archive.read(n), {'p'}, {'t'}, {'tab'}, {'br', 'cr'}) for n in names)


def hwpx_text(data):
    archive = _zip(data)
    sections = sorted((n for n in archive.namelist() if re.fullmatch(r'Contents/section\d+\.xml', n)),
                      key=lambda n: int(re.search(r'(\d+)', n).group(1)))
    if not sections:
        raise ExtractError('한글 문서 본문을 찾지 못했어요.')
    return '\n'.join(_xml_text(archive.read(n), {'p'}, {'t'}, {'tab'}, {'lineBreak'}) for n in sections)


# ---- HWP 5.0: OLE compound file + record stream ----------------------------------------------------------

def _ole_streams(data):
    if data[:8] != b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
        raise ExtractError('한글(HWP) 5.0 형식이 아니에요. 한글에서 HWPX나 PDF로 저장해 주세요.')
    sector = 1 << struct.unpack_from('<H', data, 30)[0]
    mini_sector = 1 << struct.unpack_from('<H', data, 32)[0]
    fat_count, dir_start = struct.unpack_from('<I', data, 44)[0], struct.unpack_from('<I', data, 48)[0]
    mini_cutoff, mini_fat_start, mini_fat_count = struct.unpack_from('<III', data, 56)
    difat_start, difat_count = struct.unpack_from('<II', data, 68)
    def offset(index):
        return 512 + index * sector if sector == 512 else sector * (index + 1)
    def read_sector(index):
        start = offset(index)
        if start < 0 or start + sector > len(data) + sector:
            raise ExtractError('한글 파일 구조가 손상됐어요.')
        return data[start:start + sector]
    difat = list(struct.unpack_from('<109I', data, 76))
    seen = 0
    while difat_start not in (0xFFFFFFFE, 0xFFFFFFFF) and seen < difat_count + 1:
        block = read_sector(difat_start)
        entries = struct.unpack('<%dI' % (sector // 4), block)
        difat.extend(entries[:-1]); difat_start = entries[-1]; seen += 1
    fat = []
    for index in difat[:fat_count]:
        if index >= 0xFFFFFFFA:
            break
        fat.extend(struct.unpack('<%dI' % (sector // 4), read_sector(index)))
    def chain(start, table, limit):
        result, current, guard = [], start, 0
        while current < 0xFFFFFFFA and guard < limit:
            if current >= len(table):
                raise ExtractError('한글 파일 구조가 손상됐어요.')
            result.append(current); current = table[current]; guard += 1
        return result
    def read_chain(start):
        return b''.join(read_sector(i) for i in chain(start, fat, len(fat) + 1))
    directory = read_chain(dir_start)
    entries = []
    for i in range(0, len(directory) - 127, 128):
        raw = directory[i:i + 128]
        length = struct.unpack_from('<H', raw, 64)[0]
        name = raw[:max(0, length - 2)].decode('utf-16-le', 'ignore')
        kind = raw[66]
        left, right, child = struct.unpack_from('<III', raw, 68)
        start, size = struct.unpack_from('<IQ', raw, 116)
        entries.append(dict(name=name, kind=kind, left=left, right=right, child=child, start=start, size=size & 0xFFFFFFFF))
    if not entries:
        raise ExtractError('한글 파일 구조가 손상됐어요.')
    mini_stream = read_chain(entries[0]['start']) if entries[0]['start'] < 0xFFFFFFFA else b''
    mini_fat = []
    if mini_fat_count and mini_fat_start < 0xFFFFFFFA:
        raw = read_chain(mini_fat_start)
        mini_fat = list(struct.unpack('<%dI' % (len(raw) // 4), raw))
    def stream(entry):
        if entry['size'] < mini_cutoff:
            parts = chain(entry['start'], mini_fat, len(mini_fat) + 1)
            blob = b''.join(mini_stream[i * mini_sector:(i + 1) * mini_sector] for i in parts)
        else:
            blob = read_chain(entry['start'])
        return blob[:entry['size']]
    # Build path names by walking the red-black tree from the root storage.
    paths = {}
    def visit(index, prefix, depth=0):
        if index >= len(entries) or index in (0xFFFFFFFF,) or depth > 64:
            return
        entry = entries[index]
        visit(entry['left'], prefix, depth + 1)
        path = prefix + entry['name']
        if entry['kind'] == 2:
            paths[path] = entry
        elif entry['kind'] == 1:
            visit(entry['child'], path + '/', depth + 1)
        visit(entry['right'], prefix, depth + 1)
    visit(entries[0]['child'], '')
    return paths, stream


def hwp_text(data):
    paths, stream = _ole_streams(data)
    header = paths.get('FileHeader')
    if not header:
        raise ExtractError('한글 파일 헤더를 찾지 못했어요.')
    flags = struct.unpack_from('<I', stream(header), 36)[0]
    if flags & 0x2:
        raise ExtractError('암호가 걸린 한글 파일이에요. 암호를 해제한 뒤 다시 선택해 주세요.')
    if flags & 0x4:
        raise ExtractError('배포용 한글 문서는 읽을 수 없어요. PDF로 저장한 파일을 선택해 주세요.')
    compressed = bool(flags & 0x1)
    sections = sorted((p for p in paths if re.fullmatch(r'BodyText/Section\d+', p)), key=lambda p: int(p[16:]))
    if not sections:
        raise ExtractError('한글 문서 본문을 찾지 못했어요.')
    out = []
    for path in sections:
        raw = stream(paths[path])
        if compressed:
            try:
                raw = zlib.decompressobj(-15).decompress(raw, 64 * 1024 * 1024)
            except zlib.error:
                raise ExtractError('한글 문서 압축을 풀지 못했어요.') from None
        position = 0
        while position + 4 <= len(raw):
            head = struct.unpack_from('<I', raw, position)[0]
            tag, size = head & 0x3FF, (head >> 20) & 0xFFF
            position += 4
            if size == 0xFFF:
                size = struct.unpack_from('<I', raw, position)[0]; position += 4
            if tag == 67:  # HWPTAG_PARA_TEXT
                out.append(_hwp_para(raw[position:position + size]))
            position += size
    return '\n'.join(out)


def _hwp_para(chunk):
    chars, i = [], 0
    while i + 1 < len(chunk):
        code = struct.unpack_from('<H', chunk, i)[0]
        if code in (0, 10, 13):
            chars.append('\n' if code else ''); i += 2
        elif code == 9:
            chars.append('\t'); i += 16
        elif code < 32:
            # Extended/inline controls occupy 8 WCHARs; char controls occupy 1.
            i += 16 if code in (1, 2, 3, 4, 5, 6, 7, 8, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23) else 2
        else:
            chars.append(chr(code)); i += 2
    return ''.join(chars)


# ---- PDF ----------------------------------------------------------------------------------------------------

_OBJ = re.compile(rb'(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj', re.S)


def _pdf_objects(data):
    objects = {}
    for match in _OBJ.finditer(data):
        objects[int(match.group(1))] = match.group(3)
    # Object streams (PDF 1.5+) hold many small objects, including fonts.
    for number, body in list(objects.items()):
        if b'/ObjStm' not in body:
            continue
        content = _stream(body)
        if content is None:
            continue
        n = _int(body, b'/N'); first = _int(body, b'/First')
        if not n or first is None:
            continue
        header = content[:first].split()
        for k in range(0, min(len(header), n * 2), 2):
            try:
                obj_number, obj_offset = int(header[k]), int(header[k + 1])
            except (ValueError, IndexError):
                break
            end = int(header[k + 3]) if k + 3 < len(header) else len(content) - first
            objects.setdefault(obj_number, content[first + obj_offset:first + end])
    return objects


def _int(body, key):
    match = re.search(re.escape(key) + rb'\s+(\d+)', body)
    return int(match.group(1)) if match else None


def _stream(body):
    match = re.search(rb'stream\r?\n', body)
    if not match:
        return None
    raw = body[match.end():]
    end = raw.rfind(b'endstream')
    raw = raw[:end] if end >= 0 else raw
    dictionary = body[:match.start()]
    if b'/Encrypt' in dictionary:
        return None
    found = re.search(rb'/Filter\s*(\[[^\]]*\]|/\w+)', dictionary)
    filters = re.findall(rb'/(\w+)', found.group(1)) if found else []
    for name in filters:
        try:
            if name in (b'FlateDecode', b'Fl'):
                try:
                    raw = zlib.decompressobj().decompress(raw, 64 * 1024 * 1024)
                except zlib.error:
                    raw = zlib.decompressobj().decompress(raw.rstrip(b'\r\n'), 64 * 1024 * 1024)
            elif name in (b'ASCII85Decode', b'A85'):
                data = re.sub(rb'\s', b'', raw)
                data = data[2:] if data.startswith(b'<~') else data
                data = data.split(b'~>')[0]
                raw = base64.a85decode(data)
            elif name in (b'ASCIIHexDecode', b'AHx'):
                data = re.sub(rb'[^0-9A-Fa-f]', b'', raw.split(b'>')[0])
                raw = bytes.fromhex((data + b'0' * (len(data) % 2)).decode())
            else:
                return None  # Image or unsupported text filter (LZW, DCT, JBIG2, ...)
        except (zlib.error, ValueError):
            return None
    return raw


def _cmap(data):
    mapping = {}
    for block in re.findall(rb'beginbfchar(.*?)endbfchar', data, re.S):
        for src, dst in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>', block):
            mapping[bytes.fromhex(src.decode())] = _utf16(dst)
    for block in re.findall(rb'beginbfrange(.*?)endbfrange', data, re.S):
        for src_lo, src_hi, rest in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]+>)', block):
            lo, hi, width = int(src_lo, 16), int(src_hi, 16), len(src_lo) // 2
            if hi - lo > 65535:
                continue
            if rest.startswith(b'['):
                targets = re.findall(rb'<([0-9A-Fa-f]*)>', rest)
                for offset, dst in enumerate(targets[:hi - lo + 1]):
                    mapping[(lo + offset).to_bytes(width, 'big')] = _utf16(dst)
            else:
                start = int(rest[1:-1], 16)
                for offset in range(hi - lo + 1):
                    mapping[(lo + offset).to_bytes(width, 'big')] = _utf16(b'%X' % (start + offset))
    return mapping


def _utf16(hexadecimal):
    raw = bytes.fromhex(hexadecimal.decode().zfill(len(hexadecimal) + len(hexadecimal) % 2))
    if len(raw) % 2:
        raw = b'\x00' + raw
    return raw.decode('utf-16-be', 'ignore')


def _literal(raw):
    out, i = bytearray(), 0
    escapes = {ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('b'): 8, ord('f'): 12}
    while i < len(raw):
        c = raw[i]
        if c == 0x5C and i + 1 < len(raw):
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt]); i += 2
            elif 0x30 <= nxt <= 0x37:
                digits = re.match(rb'[0-7]{1,3}', raw[i + 1:i + 4]).group(0)
                out.append(int(digits, 8) & 0xFF); i += 1 + len(digits)
            elif nxt in (0x0A, 0x0D):
                i += 2
            else:
                out.append(nxt); i += 2
        else:
            out.append(c); i += 1
    return bytes(out)


def _decode(raw, cmap):
    if cmap:
        widths = sorted({len(k) for k in cmap}, reverse=True) or [1]
        out, i = [], 0
        while i < len(raw):
            for width in widths:
                key = raw[i:i + width]
                if key in cmap:
                    out.append(cmap[key]); i += width; break
            else:
                i += widths[-1]
        return ''.join(out)
    if raw[:2] == b'\xfe\xff':
        return raw[2:].decode('utf-16-be', 'ignore')
    return raw.decode('latin-1')


_TOKEN = re.compile(rb'\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]*>|\[|\]|/[^\s/\[\]()<>]+|-?\d*\.?\d+|[A-Za-z\'"*]+', re.S)


def _content_text(content, fonts):
    out, operands, cmap, depth = [], [], None, 0
    array = None
    for match in _TOKEN.finditer(content):
        token = match.group(0)
        if token == b'[':
            array = []; continue
        if token == b']':
            operands.append(array or []); array = None; continue
        if token[:1] in (b'(', b'<'):
            raw = _literal(token[1:-1]) if token[:1] == b'(' else bytes.fromhex(re.sub(rb'\s', b'', token[1:-1]).decode().ljust(2, '0'))
            (array if array is not None else operands).append(('s', raw)); continue
        if array is not None:
            try:
                array.append(('n', float(token)))
            except ValueError:
                pass
            continue
        if token[:1] == b'/' or re.fullmatch(rb'-?\d*\.?\d+', token):
            operands.append(token); continue
        op = token
        if op == b'Tf' and operands:
            name = next((o for o in operands if isinstance(o, bytes) and o.startswith(b'/')), None)
            cmap = fonts.get(name[1:]) if name else None
        elif op in (b'Tj', b"'", b'"'):
            strings = [o for o in operands if isinstance(o, tuple) and o[0] == 's']
            if op != b'Tj':
                out.append('\n')
            if strings:
                out.append(_decode(strings[-1][1], cmap))
        elif op == b'TJ':
            items = next((o for o in reversed(operands) if isinstance(o, list)), [])
            for kind, value in items:
                if kind == 's':
                    out.append(_decode(value, cmap))
                elif value < -250:
                    out.append(' ')
        elif op in (b'Td', b'TD'):
            numbers = [o for o in operands if isinstance(o, bytes) and not o.startswith(b'/')]
            try:
                if len(numbers) >= 2 and abs(float(numbers[-1])) > 1:
                    out.append('\n')
                elif numbers and float(numbers[-2]) > 0:
                    out.append(' ')
            except (ValueError, IndexError):
                pass
        elif op in (b'T*', b'ET'):
            out.append('\n')
        operands = []
    return ''.join(out)


def pdf_text(data):
    if b'/Encrypt' in data[-4096:] or re.search(rb'/Encrypt\s+\d+\s+\d+\s+R', data):
        raise ExtractError('암호가 걸린 PDF예요. 암호를 해제한 PDF를 선택해 주세요.')
    objects = _pdf_objects(data)
    def resolve(value):
        match = re.fullmatch(rb'\s*(\d+)\s+\d+\s+R\s*', value)
        return objects.get(int(match.group(1)), b'') if match else value
    # Map font object -> ToUnicode cmap.
    font_maps = {}
    for number, body in objects.items():
        match = re.search(rb'/ToUnicode\s+(\d+)\s+\d+\s+R', body)
        if match:
            cmap_body = objects.get(int(match.group(1)))
            content = _stream(cmap_body) if cmap_body else None
            if content:
                font_maps[number] = _cmap(content)
    pages = [(n, b) for n, b in objects.items() if re.search(rb'/Type\s*/Page(?![a-zA-Z])', b)]
    # Follow the page tree order when available; object numbers are only a fallback.
    order = []
    def walk(number, depth=0):
        body = objects.get(number, b'')
        if depth > 32:
            return
        if re.search(rb'/Type\s*/Pages\b', body):
            kids = re.search(rb'/Kids\s*\[([^\]]*)\]', body)
            for ref in re.findall(rb'(\d+)\s+\d+\s+R', kids.group(1) if kids else b''):
                walk(int(ref), depth + 1)
        elif re.search(rb'/Type\s*/Page(?![a-zA-Z])', body):
            order.append(number)
    root = next((n for n, b in objects.items() if re.search(rb'/Type\s*/Catalog\b', b)), None)
    pages_ref = re.search(rb'/Pages\s+(\d+)\s+\d+\s+R', objects.get(root, b'')) if root else None
    if pages_ref:
        walk(int(pages_ref.group(1)))
    lookup = dict(pages)
    pages = [(n, lookup[n]) for n in order if n in lookup] or sorted(pages)
    out = []
    for _, page in pages:
        fonts = {}
        resources = re.search(rb'/Resources\s*(\d+\s+\d+\s+R|<<.*)', page, re.S)
        resource_body = resolve(resources.group(1)) if resources else b''
        font_dict = re.search(rb'/Font\s*(\d+\s+\d+\s+R|<<(.*?)>>)', resource_body, re.S)
        if font_dict:
            entries = resolve(font_dict.group(1)) if font_dict.group(2) is None else font_dict.group(2)
            for name, ref in re.findall(rb'/([^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R', entries):
                if int(ref) in font_maps:
                    fonts[name] = font_maps[int(ref)]
        contents = re.search(rb'/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)', page)
        if not contents:
            continue
        refs = re.findall(rb'(\d+)\s+\d+\s+R', contents.group(1))
        stream_bytes = b''
        for ref in refs:
            body = objects.get(int(ref))
            decoded = _stream(body) if body else None
            if decoded:
                stream_bytes += decoded + b'\n'
        out.append(_content_text(stream_bytes, fonts))
    text = '\n\n'.join(out)
    if not text.strip():
        raise ExtractError('PDF에서 글자를 찾지 못했어요. 스캔한 이미지 PDF라면 내용을 복사해 붙여 넣어 주세요.')
    return text
