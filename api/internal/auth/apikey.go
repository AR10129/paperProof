// Package auth implements API key generation and verification.
//
// Key format: "pp_" + 8-char lookup prefix + "_" + 43-char base64url secret.
// Only sha256(full key) is stored; keys carry 256 bits of entropy, so a fast
// hash is appropriate (ADR-0012). The prefix is stored in clear for lookup.
package auth

import (
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/base64"
	"errors"
	"strings"
)

const (
	keyScheme   = "pp"
	prefixLen   = 8
	secretBytes = 32
)

var ErrMalformedKey = errors.New("malformed api key")

var prefixAlphabet = []byte("abcdefghijkmnopqrstuvwxyz23456789") // no l/1/0 confusion

// GenerateAPIKey returns the full key (shown once) plus its prefix and hash.
func GenerateAPIKey() (full, prefix string, hash []byte, err error) {
	pb := make([]byte, prefixLen)
	if _, err = rand.Read(pb); err != nil {
		return "", "", nil, err
	}
	for i := range pb {
		pb[i] = prefixAlphabet[int(pb[i])%len(prefixAlphabet)]
	}
	sb := make([]byte, secretBytes)
	if _, err = rand.Read(sb); err != nil {
		return "", "", nil, err
	}
	prefix = string(pb)
	full = keyScheme + "_" + prefix + "_" + base64.RawURLEncoding.EncodeToString(sb)
	return full, prefix, HashAPIKey(full), nil
}

// ParseAPIKey validates the shape of a key and returns its lookup prefix.
func ParseAPIKey(full string) (prefix string, err error) {
	parts := strings.Split(full, "_")
	// base64url may itself contain "_", so rejoin the tail.
	if len(parts) < 3 || parts[0] != keyScheme || len(parts[1]) != prefixLen {
		return "", ErrMalformedKey
	}
	secret := strings.Join(parts[2:], "_")
	raw, err := base64.RawURLEncoding.DecodeString(secret)
	if err != nil || len(raw) != secretBytes {
		return "", ErrMalformedKey
	}
	return parts[1], nil
}

func HashAPIKey(full string) []byte {
	h := sha256.Sum256([]byte(full))
	return h[:]
}

// VerifyAPIKey compares in constant time.
func VerifyAPIKey(full string, storedHash []byte) bool {
	return subtle.ConstantTimeCompare(HashAPIKey(full), storedHash) == 1
}
