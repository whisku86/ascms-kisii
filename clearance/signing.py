"""PKCS#7 (adbe.pkcs7.detached) PDF signature added as an incremental update."""
import datetime as dt
import os
import re
from io import BytesIO
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509.oid import NameOID
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, NumberObject

SIGNATURE_BYTES = 8192


def create_signer(key_path, cert_path, password=""):
    """Write a self-signed key pair. Replace with a CA-issued certificate for real use."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "KE"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ASCMS self-signed (development)"),
        x509.NameAttribute(NameOID.COMMON_NAME, "ASCMS Development Signer"),
    ])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=730))
            .add_extension(x509.KeyUsage(True, True, False, False, False, False, False, False, False), True)
            .sign(key, hashes.SHA256()))
    encryption = (serialization.BestAvailableEncryption(password.encode())
                  if password else serialization.NoEncryption())
    key_path, cert_path = Path(key_path), Path(cert_path)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8, encryption))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def load_signer(key_path, cert_path, password="", allow_create=False):
    if not Path(key_path).exists() or not Path(cert_path).exists():
        if not allow_create:
            raise RuntimeError("Signing key not found. Run: python manage.py generate_signing_key")
        create_signer(key_path, cert_path, password)
    key = serialization.load_pem_private_key(Path(key_path).read_bytes(), password.encode() or None)
    cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    return key, cert


def _serialise(number, obj):
    stream = BytesIO()
    obj.write_to_stream(stream)
    return b"%d 0 obj\n%s\nendobj\n" % (number, stream.getvalue())


def sign_pdf(pdf_bytes, key, cert, reason="Signed"):
    """Sign a classic-xref PDF such as ReportLab produces."""
    reader = PdfReader(BytesIO(pdf_bytes))
    trailer = reader.trailer
    root_ref = trailer.raw_get("/Root")
    page_ref = reader.pages[0].indirect_reference
    size = int(trailer["/Size"])
    previous_xref = int(re.findall(rb"startxref\s+(\d+)", pdf_bytes)[-1])
    signature_number, field_number = size, size + 1

    safe_reason = re.sub(r"[^A-Za-z0-9 .\-]", "", reason)
    when = dt.datetime.now(dt.timezone.utc).strftime("D:%Y%m%d%H%M%S+00'00'")
    placeholder = b"/ByteRange [0 0000000000 0000000000 0000000000]"
    signature = (
        b"%d 0 obj\n<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached " % signature_number
        + placeholder
        + b" /Contents <" + b"0" * (SIGNATURE_BYTES * 2) + b">"
        + f" /M ({when}) /Name (ASCMS Registrar Signing) /Reason ({safe_reason}) >>\nendobj\n".encode()
    )
    field = (
        b"%d 0 obj\n<< /Type /Annot /Subtype /Widget /FT /Sig /T (RegistrarSignature) "
        b"/Rect [0 0 0 0] /F 132 /P %d 0 R /V %d 0 R >>\nendobj\n"
        % (field_number, page_ref.idnum, signature_number)
    )
    field_ref = IndirectObject(field_number, 0, reader)
    page = DictionaryObject(reader.get_object(page_ref))
    page[NameObject("/Annots")] = ArrayObject([field_ref])
    root = DictionaryObject(reader.get_object(root_ref))
    root[NameObject("/AcroForm")] = DictionaryObject({
        NameObject("/Fields"): ArrayObject([field_ref]),
        NameObject("/SigFlags"): NumberObject(3),
    })

    objects = {
        root_ref.idnum: _serialise(root_ref.idnum, root),
        page_ref.idnum: _serialise(page_ref.idnum, page),
        signature_number: signature,
        field_number: field,
    }
    output = bytearray(pdf_bytes)
    if not output.endswith(b"\n"):
        output += b"\n"
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(output)
        output += objects[number]

    xref_at = len(output)
    output += b"xref\n"
    for number in sorted(offsets):
        output += b"%d 1\n%010d 00000 n \n" % (number, offsets[number])
    extra = f"/Size {size + 2} /Root {root_ref.idnum} 0 R /Prev {previous_xref}"
    if "/Info" in trailer:
        extra += f" /Info {trailer.raw_get('/Info').idnum} 0 R"
    identifiers = re.findall(rb"/ID\s*\[(.*?)\]", pdf_bytes, re.S)
    output += b"trailer\n<< " + extra.encode()
    if identifiers:
        output += b" /ID [" + identifiers[-1] + b"]"
    output += b" >>\nstartxref\n%d\n%%%%EOF\n" % xref_at

    # Everything except the /Contents hex string is covered by the signature.
    start = output.index(b"/Contents <", offsets[signature_number]) + len(b"/Contents ")
    end = start + SIGNATURE_BYTES * 2 + 2
    byte_range = b"/ByteRange [0 %010d %010d %010d]" % (start, end, len(output) - end)
    at = output.index(placeholder, offsets[signature_number])
    output[at:at + len(placeholder)] = byte_range

    signed_data = bytes(output[:start] + output[end:])
    blob = (pkcs7.PKCS7SignatureBuilder()
            .set_data(signed_data)
            .add_signer(cert, key, hashes.SHA256())
            .sign(serialization.Encoding.DER,
                  [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary]))
    if len(blob) > SIGNATURE_BYTES:
        raise RuntimeError("Signature is larger than the reserved space.")
    output[start + 1:end - 1] = blob.hex().encode().ljust(SIGNATURE_BYTES * 2, b"0")
    return bytes(output)
