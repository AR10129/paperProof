package upload

import (
	"archive/zip"
	"bytes"
	"errors"
	"fmt"
	"image"
	"image/png"
	"testing"
)

var lim = Limits{MaxBytes: 1 << 20, MaxPages: 10, MaxImagePixels: 1000 * 1000}

func minimalPDF(pages int) []byte {
	return []byte(fmt.Sprintf("%%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"+
		"2 0 obj\n<< /Type /Pages /Kids [] /Count %d >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%%%EOF\n", pages))
}

func pngOf(w, h int) []byte {
	var b bytes.Buffer
	_ = png.Encode(&b, image.NewGray(image.Rect(0, 0, w, h)))
	return b.Bytes()
}

func docx() []byte {
	var b bytes.Buffer
	zw := zip.NewWriter(&b)
	f, _ := zw.Create("[Content_Types].xml")
	_, _ = f.Write([]byte(`<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">` +
		`<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>`))
	f, _ = zw.Create("word/document.xml")
	_, _ = f.Write([]byte(`<w:document/>`))
	_ = zw.Close()
	return b.Bytes()
}

func plainZip() []byte {
	var b bytes.Buffer
	zw := zip.NewWriter(&b)
	f, _ := zw.Create("a.txt")
	_, _ = f.Write([]byte("hi"))
	_ = zw.Close()
	return b.Bytes()
}

func TestInspect(t *testing.T) {
	cases := []struct {
		name     string
		data     []byte
		wantMime string
		wantCode string
	}{
		{"pdf", minimalPDF(3), MimePDF, ""},
		{"pdf too many pages", minimalPDF(11), "", "too_many_pages"},
		{"png", pngOf(10, 10), MimePNG, ""},
		{"png too many pixels", pngOf(2000, 1000), "", "image_too_large"},
		{"docx", docx(), MimeDOCX, ""},
		{"zip disguised as docx", plainZip(), "", "unsupported_type"},
		{"exe disguised as pdf", append([]byte("MZ\x90\x00"), make([]byte, 100)...), "", "unsupported_type"},
		{"html", []byte("<!doctype html><html><body>x</body></html>"), "", "unsupported_type"},
		{"empty", nil, "", "empty_file"},
		{"too big", append(minimalPDF(1), make([]byte, 2<<20)...), "", "file_too_large"},
		{"truncated png", pngOf(10, 10)[:20], "", "corrupt_image"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			res, err := Inspect(bytes.NewReader(tc.data), int64(len(tc.data)), lim)
			if tc.wantCode != "" {
				var rj *Rejection
				if !errors.As(err, &rj) || rj.Code != tc.wantCode {
					t.Fatalf("want rejection %q, got %v", tc.wantCode, err)
				}
				return
			}
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if res.Mime != tc.wantMime {
				t.Fatalf("mime = %q, want %q", res.Mime, tc.wantMime)
			}
		})
	}
}

func TestProbeAcrossChunkBoundary(t *testing.T) {
	pad := bytes.Repeat([]byte(" "), (1<<20)-20)
	data := append(append([]byte("%PDF-1.4\n"), pad...), []byte("<< /Type /Pages /Count 42 >>")...)
	n, err := probePDFPageCount(bytes.NewReader(data))
	if err != nil || n != 42 {
		t.Fatalf("got %d, %v", n, err)
	}
}

func TestProbeLargeKidsArrayAcrossChunkBoundary(t *testing.T) {
	// A flat page tree for 5000 pages: /Kids is ~45 KB, far more than the old
	// 512-byte overlap, and it straddles the 1 MiB chunk boundary.
	var kids bytes.Buffer
	for i := range 5000 {
		fmt.Fprintf(&kids, "%d 0 R ", i+10)
	}
	dict := []byte("<< /Type /Pages /Kids [" + kids.String() + "] /Count 5000 >>")
	pad := bytes.Repeat([]byte(" "), (1<<20)-len(dict)/2)
	data := append(append([]byte("%PDF-1.4\n"), pad...), dict...)
	n, err := probePDFPageCount(bytes.NewReader(data))
	if err != nil || n != 5000 {
		t.Fatalf("got %d, %v", n, err)
	}
}
