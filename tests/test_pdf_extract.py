"""Synthetic PDF files only; test local worker and actual Telegram dispatch offline."""
import asyncio
import importlib
import io
import json
import os
import subprocess
import unittest
from unittest.mock import patch, AsyncMock

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from tools.pdf_extract import extract_pdf_text, MAX_BYTES, MAX_CHARS, PdfInputError, BoundedPdfBuffer


def pdf_bytes(text="Synthetic NOVA test", pages=1, encrypted=False):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=400, height=300)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"):writer._add_object(font)})})
            stream=DecodedStreamObject()
            stream.set_data(("BT /F1 14 Tf 50 200 Td ("+text+") Tj ET").encode("ascii"))
            page[NameObject("/Contents")]=writer._add_object(stream)
    if encrypted:
        writer.encrypt("synthetic-test")
    stream=io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


@unittest.skipUnless(os.name == "posix", "worker hard resource limits are POSIX")
class WorkerTests(unittest.TestCase):
    def test_extract_real_pdf_without_model(self):
        out=extract_pdf_text(pdf_bytes("Example invoice line",2))
        self.assertIn("Example invoice line",out["text"])
        self.assertEqual(out["processed_pages"],2)
        self.assertEqual(out["total_pages"],2)
        self.assertFalse(out["truncated"])

    def test_pages_and_output_bounded(self):
        out=extract_pdf_text(pdf_bytes("x"*3000,12))
        self.assertEqual(out["total_pages"],12)
        self.assertLessEqual(out["processed_pages"],10)
        self.assertLessEqual(len(out["text"]),MAX_CHARS)
        self.assertTrue(out["truncated"])

    def test_blank_pdf_is_not_mistaken_for_ocr(self):
        with self.assertRaisesRegex(PdfInputError,"OCR"):
            extract_pdf_text(pdf_bytes("",1))

    def test_encrypted_not_decrypted(self):
        with self.assertRaisesRegex(PdfInputError,"паролем"):
            extract_pdf_text(pdf_bytes(encrypted=True))

    def test_worker_unicode_output_bound_and_metadata_validation(self):
        # Supplementary Unicode uses 12 bytes per codepoint in JSON escapes.
        valid = {"text": "📄"*10000, "total_pages": 2, "processed_pages": 1,
                 "empty_pages": 0, "truncated": True}
        def complete(payload):
            return subprocess.CompletedProcess([],0,json.dumps(payload,ensure_ascii=True).encode(),b"")
        self.assertGreater(len(complete(valid).stdout),100000)
        with patch("tools.pdf_extract.subprocess.run",return_value=complete(valid)):
            self.assertEqual(len(extract_pdf_text(b"%PDF-1.6")["text"]),10000)
        for payload in [
            {"text":"ok"},
            dict(valid, processed_pages=True),
            dict(valid, empty_pages=1),
            dict(valid, truncated=False),
            dict(valid, text="\ud800"),
            {"error":[]},
        ]:
            with self.subTest(payload=str(payload)[:120]), patch("tools.pdf_extract.subprocess.run",return_value=complete(payload)):
                with self.assertRaises(PdfInputError):
                    extract_pdf_text(b"%PDF-1.6")

    def test_magic_corruption_and_size(self):
        for data in [b"not a pdf",b"%PDF-1.6\ninvalid", b"%PDF-"+b"x"*MAX_BYTES]:
            with self.subTest(length=len(data)), self.assertRaises(PdfInputError):
                extract_pdf_text(data)
        with BoundedPdfBuffer() as buf:
            with self.assertRaises(PdfInputError):
                buf.write(b"x"*(MAX_BYTES+1))


class TelegramPdfRoutes(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ,{"BOT_TOKEN":"123456:synthetic-offline","NOVA_ALLOWED_USER_IDS":"71"}):
            cls.b=importlib.import_module("bot")

    async def test_real_dispatcher_private_to_caller_only(self):
        from aiogram import Bot
        from aiogram.client.session.base import BaseSession
        from aiogram.types import Message,Update
        payload=pdf_bytes("Synthetic extracted text")
        sent=[]
        class Session(BaseSession):
            async def close(self): pass
            async def stream_content(self,*a,**kw):
                raise AssertionError("Unexpected network request")
                yield
            async def make_request(self,bot,method,timeout=None):
                if method.__api_method__ not in {"sendMessage","sendDocument"}:
                    raise AssertionError("Unexpected outbound action")
                sent.append(method)
                result = {"message_id":100+len(sent),"date":1,"chat":{"id":method.chat_id,"type":"private"}}
                if method.__api_method__ == "sendMessage":
                    result["text"] = method.text
                else:
                    result["caption"] = method.caption
                    result["document"] = {"file_id":"synthetic-txt","file_unique_id":"unique-txt","file_name":"nova-pdf-text.txt"}
                return Message.model_validate(result,context={"bot":bot})
        client=Bot("123456:synthetic",session=Session())
        async def download(file_id,destination,timeout):
            self.assertEqual(file_id,"synthetic-id")
            destination.write(payload)
            destination.seek(0)
            return destination
        async def dispatch(uid=71,kind="private",name="a.pdf",size=len(payload),mime="application/pdf"):
            update=Update.model_validate({"update_id":42,"message":{"message_id":2,"date":1,"chat":{"id":uid if kind=="private" else -10001,"type":kind},
                "from":{"id":uid,"is_bot":False,"first_name":"Тест"},
                "document":{"file_id":"synthetic-id","file_unique_id":"unique","file_name":name,"mime_type":mime,"file_size":size}}},context={"bot":client})
            await self.b.dp.feed_update(client,update)
        with patch.object(self.b,"ALLOWED_USER_IDS",frozenset({71})),patch.object(client,"download",new=AsyncMock(side_effect=download)) as dl,patch.object(self.b.nova,"think",side_effect=AssertionError("Must not call AI")):
            self.b.PDF_TASKS.clear();self.b.PDF_LAST.clear()
            await dispatch(uid=72);await dispatch(kind="group");await dispatch(size=MAX_BYTES+1);await dispatch(name="x.jpg",mime="image/jpeg")
            dl.assert_not_called()
            sent.clear()
            await dispatch()
            dl.assert_awaited_once()
            self.assertTrue(all(m.chat_id==71 for m in sent))
            self.assertIn("Synthetic extracted text","\n".join(m.text for m in sent))
            self.assertIn("не сохраняю","\n".join(m.text for m in sent))
            self.assertFalse(self.b.PDF_TASKS)
            await dispatch()
            dl.assert_awaited_once()
            # Long output must be a complete UTF-8 document, in the same private
            # chat only, with no AI, filesystem write or split result messages.
            self.b.PDF_LAST.clear()
            sent.clear()
            payload = pdf_bytes("Long invoice line "+("x"*4500))
            await dispatch(size=len(payload))
            self.assertEqual(dl.await_count,2)
            self.assertTrue(all(m.chat_id==71 for m in sent))
            docs = [m for m in sent if m.__api_method__=="sendDocument"]
            self.assertEqual(len(docs),1)
            self.assertEqual(docs[0].document.filename,"nova-pdf-text.txt")
            self.assertIn("Long invoice line",docs[0].document.data.decode("utf-8"))
            self.assertIn("x"*4500,docs[0].document.data.decode("utf-8"))
            self.assertIn("не сохраняю",docs[0].caption)
            self.assertEqual(len(sent),2) # progress + attachment, not 4 text bubbles
            self.assertFalse(self.b.PDF_TASKS)
        await client.session.close()
