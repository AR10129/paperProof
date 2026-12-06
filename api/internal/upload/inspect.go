// Package upload validates uploaded files by content, before anything is stored
// (edge cases #4 disguised files and #5 oversized inputs).
package upload

import (
	"bytes"
	"errors"
	"fmt"
	"image"
	_ "image/jpeg" // register decoders for DecodeConfig
	_ "image/png"
	"io"
	"regexp"
	"strconv"

	"github.com/gabriel-vasile/mimetype"
	_ "golang.org/x/image/tiff"
)

const (
	MimePDF  = "application/pdf"
	MimePNG  = "image/png"
	MimeJPEG = "image/jpeg"
	MimeTIFF = "image/tiff"
	MimeDOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)

var allowed = map[string]bool{MimePDF: true, MimePNG: true, MimeJPEG: true, MimeTIFF: true, MimeDOCX: true}

func init() {
	// OOXML detection needs to see [Content_Types].xml, which can sit beyond the
	// default 3 KiB window.
	mimetype.SetLimit(1 << 20)
}

// Limits are the effective (tenant ∩ global) limits for one upload.
type Limits struct {
	MaxBytes       int64
	MaxPages       int
	MaxImagePixels int64
}

// Rejection is a client error with a stable machine-readable code.
type Rejection struct {
	Status  int
	Code    string
	Message string
}

func (r *Rejection) Error() string { return r.Code + ": " + r.Message }

func reject(status int, code, format string, a ...any) *Rejection {
	return &Rejection{Status: status, Code: code, Message: fmt.Sprintf(format, a...)}
}

// Result describes an accepted file.
type Result struct {
	Mime        string
	PagesProbe  int // 0 when unknown; worker enforces the exact limit
	ImagePixels int64
}

// Inspect checks content type and limits. r must be positioned at the start
// of the file and size must be its exact length.
func Inspect(r io.ReadSeeker, size int64, lim Limits) (Result, error) {
	if size == 0 {
		return Result{}, reject(422, "empty_file", "file is empty")
	}
	if size > lim.MaxBytes {
		return Result{}, reject(413, "file_too_large", "file is %d bytes; limit is %d", size, lim.MaxBytes)
	}
	mt, err := mimetype.DetectReader(r)
	if err != nil {
		return Result{}, fmt.Errorf("detect mime: %w", err)
	}
	if _, err := r.Seek(0, io.SeekStart); err != nil {
		return Result{}, err
	}
	mime := mt.String()
	// mimetype may append parameters (e.g. "; charset=..."); compare base type.
	base := mime
	if i := bytes.IndexByte([]byte(mime), ';'); i >= 0 {
		base = mime[:i]
	}
	if !allowed[base] {
		return Result{}, reject(415, "unsupported_type",
			"detected content type %q; accepted: PDF, PNG, JPEG, TIFF, DOCX", base)
	}
	res := Result{Mime: base}

	switch base {
	case MimePNG, MimeJPEG, MimeTIFF:
		cfg, _, err := image.DecodeConfig(r)
		if err != nil {
			return Result{}, reject(422, "corrupt_image", "cannot read image header: %v", err)
		}
		res.ImagePixels = int64(cfg.Width) * int64(cfg.Height)
		if cfg.Width <= 0 || cfg.Height <= 0 || res.ImagePixels > lim.MaxImagePixels {
			return Result{}, reject(422, "image_too_large",
				"image is %dx%d; limit is %d pixels", cfg.Width, cfg.Height, lim.MaxImagePixels)
		}
	case MimePDF:
		n, err := probePDFPageCount(r)
		if err != nil {
			return Result{}, err
		}
		res.PagesProbe = n
		if n > lim.MaxPages {
			return Result{}, reject(422, "too_many_pages", "PDF declares %d pages; limit is %d", n, lim.MaxPages)
		}
	}
	if _, err := r.Seek(0, io.SeekStart); err != nil {
		return Result{}, err
	}
	return res, nil
}

var countRe = regexp.MustCompile(`/Type\s*/Pages\b[^>]*?/Count\s+(\d{1,9})|/Count\s+(\d{1,9})[^>]*?/Type\s*/Pages\b`)

// probePDFPageCount returns the largest /Count found in an uncompressed /Pages
// dictionary. It is a cheap pre-storage guard, not an exact count: page trees
// inside compressed object streams are invisible here, and the worker enforces
// the exact limit after qpdf normalization.
func probePDFPageCount(r io.Reader) (int, error) {
	const chunk = 1 << 20
	// The overlap must hold a whole /Pages dictionary that straddles a chunk
	// boundary: its /Kids array is ~8 bytes per child ("123 0 R "), so 256 KiB
	// covers a flat page tree of ~30k pages.
	const overlap = 256 << 10
	buf := make([]byte, 0, chunk+overlap)
	tmp := make([]byte, chunk)
	maxCount := 0
	for {
		n, err := r.Read(tmp)
		buf = append(buf, tmp[:n]...)
		for _, m := range countRe.FindAllSubmatch(buf, -1) {
			s := m[1]
			if len(s) == 0 {
				s = m[2]
			}
			if v, convErr := strconv.Atoi(string(s)); convErr == nil && v > maxCount {
				maxCount = v
			}
		}
		if len(buf) > overlap {
			buf = append(buf[:0], buf[len(buf)-overlap:]...)
		}
		if errors.Is(err, io.EOF) {
			return maxCount, nil
		}
		if err != nil {
			return 0, err
		}
	}
}
