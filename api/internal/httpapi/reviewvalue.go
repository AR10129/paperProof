package httpapi

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"
)

// A value typed by a person is stored in the same shape as one the pipeline normalized
// (schemas/extraction), or it is refused: exports and evals read both.

var (
	moneyFields = map[string]bool{"subtotal": true, "tax_total": true, "total_amount": true, "amount_due": true}
	dateFields  = map[string]bool{"invoice_date": true, "due_date": true, "date": true, "effective_date": true, "expiration_date": true}

	amountRe   = regexp.MustCompile(`^-?\d{1,15}(\.\d{1,6})?$`)
	currencyRe = regexp.MustCompile(`^[A-Z]{3}$`)
	spaceRe    = regexp.MustCompile(`\s+`)
)

const (
	maxTextValue = 20000 // a whole clause
	maxParties   = 50
	maxDays      = 36500
)

type moneyValue struct {
	Amount   string  `json:"amount"`
	Currency *string `json:"currency"`
}

func normalizeValue(field string, raw json.RawMessage) (json.RawMessage, error) {
	switch {
	case moneyFields[field]:
		var m moneyValue
		if err := strict(raw, &m); err != nil {
			return nil, errors.New(`an amount is {"amount": "1234.50", "currency": "USD"}`)
		}
		if !amountRe.MatchString(m.Amount) {
			return nil, errors.New("the amount must be digits with a point, like 1234.50")
		}
		if m.Currency != nil && !currencyRe.MatchString(*m.Currency) {
			return nil, errors.New("the currency must be a three-letter code, like USD")
		}
		return json.Marshal(m)
	case field == "renewal_notice_days":
		var n int
		if err := strict(raw, &n); err != nil || n < 0 || n > maxDays {
			return nil, errors.New("the notice period must be a whole number of days")
		}
		return json.Marshal(n)
	case field == "parties":
		var names []string
		if err := strict(raw, &names); err != nil || len(names) == 0 || len(names) > maxParties {
			return nil, fmt.Errorf("parties must be a list of 1 to %d names", maxParties)
		}
		for i, n := range names {
			if names[i] = clean(n); names[i] == "" || len(n) > 500 {
				return nil, errors.New("a party name is empty or too long")
			}
		}
		return json.Marshal(names)
	}
	var text string
	if err := strict(raw, &text); err != nil {
		return nil, errors.New("the value must be text")
	}
	text = clean(text)
	switch {
	case text == "" || len(text) > maxTextValue:
		return nil, errors.New("the value is empty or too long; use not_present if the document does not have it")
	case dateFields[field]:
		if _, err := time.Parse(time.DateOnly, text); err != nil {
			return nil, errors.New("the date must be a real one, written 2026-05-13")
		}
	case field == "currency" && !currencyRe.MatchString(text):
		return nil, errors.New("the currency must be a three-letter code, like USD")
	}
	return json.Marshal(text)
}

func clean(s string) string { return strings.TrimSpace(spaceRe.ReplaceAllString(s, " ")) }

func strict(raw json.RawMessage, into any) error {
	if len(raw) == 0 || bytes.Equal(bytes.TrimSpace(raw), []byte("null")) {
		return errors.New("no value")
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	return dec.Decode(into)
}

// sameJSON compares values, not bytes: Postgres stores jsonb with its own key order.
func sameJSON(a, b []byte) bool {
	var x, y any
	if json.Unmarshal(rawOrNull(a), &x) != nil || json.Unmarshal(rawOrNull(b), &y) != nil {
		return false
	}
	p, _ := json.Marshal(x)
	q, _ := json.Marshal(y)
	return bytes.Equal(p, q)
}
