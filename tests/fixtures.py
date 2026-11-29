import subprocess
import zlib
from textwrap import wrap


EXAMPLE = [
    ["The House by the Sea", "The sea was quiet that morning. The old house stood above the beach. Nobody had opened its windows for many years.",
     "Maria walked to the door with a letter in her hand. She heard a bird singing in the garden."],
    ["The Letter", "Inside the house, there was a wooden table and a blue cup. Maria sat down and opened the letter.",
     "Her brother had written only three words: I am coming. She smiled and opened the window."],
]


def _pdf(objects):
    document = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(document))
        document.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(document)
    document.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        document.extend(f"{offset:010d} 00000 n \n".encode())
    document.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(document)


def _stream(commands, attributes=b""):
    return b"<< /Length " + str(len(commands)).encode() + b" " + attributes + b" >>\nstream\n" + commands + b"\nendstream"


def text_pdf(pages):
    references = " ".join(f"{4 + index * 2} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{references}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for lines in pages:
        content_id = len(objects) + 2
        objects.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                        f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>").encode())
        commands = [b"BT /F1 16 Tf 50 730 Td"]
        for paragraph in lines:
            for line in wrap(paragraph, width=61):
                encoded = line.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
                commands.append(b"(" + encoded + b") Tj 0 -19 Td")
            commands.append(b"0 -15 Td")
        commands.append(b"ET")
        objects.append(_stream(b"\n".join(commands)))
    return _pdf(objects)


def scanned_pdf(directory):
    source = directory / "ocr-source.pdf"
    source.write_bytes(text_pdf([["The blue house is beside the ocean.", "The children are reading a book."]]))
    target = directory / "ocr-image"
    subprocess.run(["pdftoppm", "-singlefile", "-gray", "-scale-to", "1400", str(source), str(target)],
                   check=True, capture_output=True)
    _, dimensions, _, pixels = target.with_suffix(".pgm").read_bytes().split(b"\n", 3)
    width, height = dimensions.split()
    image = b"/Type /XObject /Subtype /Image /Width " + width + b" /Height " + height
    image += b" /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode"
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /XObject << /Scan 5 0 R >> >> /Contents 4 0 R >>",
        _stream(b"q 612 0 0 792 0 0 cm /Scan Do Q"),
        _stream(zlib.compress(pixels), image),
    ])
