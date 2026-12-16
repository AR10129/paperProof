package httpapi

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"net/http"
	"regexp"
	"slices"
	"strings"
)

var csvHeader = []string{"document", "doc_type", "pages", "field", "row", "value", "currency", "status", "confidence", "page", "quote"}

var plainNumber = regexp.MustCompile(`^-?[0-9][0-9.,]*$`)

// safeCell: a spreadsheet runs a cell that starts with one of these as a formula, and the text is from
// a file somebody sent us.
func safeCell(s string) string {
	if s != "" && strings.ContainsRune("=+-@\t\r\n", rune(s[0])) && !plainNumber.MatchString(s) {
		return "'" + s
	}
	return s
}

// csvValue flattens a value: amounts are {amount, currency}, parties are a list.
func csvValue(raw json.RawMessage) (value, currency string) {
	var v any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber() // a float64 would turn 1000000 into 1e+06
	if dec.Decode(&v) != nil || v == nil {
		return "", ""
	}
	switch v := v.(type) {
	case string:
		return v, ""
	case map[string]any:
		if a, ok := v["amount"]; ok {
			currency, _ = v["currency"].(string)
			return fmt.Sprint(a), currency
		}
	case []any:
		parts := make([]string, len(v))
		for i, x := range v {
			parts[i] = fmt.Sprint(x)
		}
		return strings.Join(parts, "; "), ""
	}
	return string(raw), ""
}

// writeResultCSV writes one line per field and, below them, one per cell of the line items.
func writeResultCSV(w http.ResponseWriter, id string, subs []*subDocumentDTO) error {
	w.Header().Set("Content-Type", "text/csv; charset=utf-8")
	w.Header().Set("Content-Disposition", `attachment; filename="`+id+`.csv"`)
	out := csv.NewWriter(w)
	write := func(cells ...string) {
		for i := range cells {
			cells[i] = safeCell(cells[i])
		}
		_ = out.Write(cells) // kept by out.Error
	}
	write(slices.Clone(csvHeader)...)
	for _, d := range subs {
		pages := fmt.Sprintf("%d to %d", d.PageStart, d.PageEnd) // "3-4" would open as a date
		names := make([]string, 0, len(d.Fields))
		for n := range d.Fields {
			names = append(names, n)
		}
		slices.Sort(names)
		for _, n := range names {
			f := d.Fields[n]
			value, currency := csvValue(f.Value)
			var evidence []struct {
				Page  *int   `json:"page"`
				Quote string `json:"quote"`
			}
			_ = json.Unmarshal(f.Evidence, &evidence)
			confidence, page, quote := "", "", ""
			if f.Confidence != nil {
				confidence = fmt.Sprintf("%.3f", *f.Confidence)
			}
			if len(evidence) > 0 {
				quote = evidence[0].Quote
				if evidence[0].Page != nil {
					page = fmt.Sprint(*evidence[0].Page)
				}
			}
			status := f.Status
			if !f.Settled && f.Route != nil && *f.Route == needsReview {
				status += ", not reviewed"
			}
			write(d.ID, d.DocType, pages, n, "", value, currency, status, confidence, page, quote)
		}
		for i, raw := range d.LineItems {
			var item map[string]json.RawMessage
			if json.Unmarshal(raw, &item) != nil {
				continue
			}
			for _, n := range []string{"description", "quantity", "unit_price", "amount"} {
				if value, currency := csvValue(item[n]); value != "" {
					write(d.ID, d.DocType, pages, "line_item."+n, fmt.Sprint(i+1), value, currency, "", "", "", "")
				}
			}
		}
	}
	out.Flush()
	return out.Error()
}
