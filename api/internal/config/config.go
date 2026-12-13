// Package config loads service configuration from the environment.
// Secrets are only ever read from the environment, never from files in the repo.
package config

import (
	"fmt"
	"net/netip"
	"os"
	"strconv"
	"strings"
	"time"
)

type Config struct {
	HTTPAddr    string
	DatabaseURL string
	S3Endpoint  string
	S3AccessKey string
	S3SecretKey string
	S3Bucket    string
	S3UseSSL    bool
	MaxUploadMB int64 // global hard cap; tenant settings may only lower it
	// MaxConcurrentUploads * MaxUploadMB must fit in the upload spool (/tmp).
	MaxConcurrentUploads int
	TrustedProxies       []netip.Prefix // peers whose X-Forwarded-For is believed
	ShutdownTimeout      time.Duration
	OTLPEndpoint         string // empty disables trace export
	SecretKey            string // encrypts webhook secrets; empty turns webhooks off
	InsecureCookies      bool   // development only: session cookie over plain HTTP
	WebhookPrivate       bool   // development only: webhooks to http:// and private addresses
}

func Load() (Config, error) {
	c := Config{
		HTTPAddr:        getenv("PP_HTTP_ADDR", ":8080"),
		DatabaseURL:     os.Getenv("PP_DATABASE_URL"),
		S3Endpoint:      os.Getenv("PP_S3_ENDPOINT"),
		S3AccessKey:     os.Getenv("PP_S3_ACCESS_KEY"),
		S3SecretKey:     os.Getenv("PP_S3_SECRET_KEY"),
		S3Bucket:        getenv("PP_S3_BUCKET", "paperproof"),
		ShutdownTimeout: 15 * time.Second,
		OTLPEndpoint:    os.Getenv("OTEL_EXPORTER_OTLP_ENDPOINT"),
		SecretKey:       os.Getenv("PP_SECRET_KEY"),
	}
	var err error
	for name, into := range map[string]*bool{
		"PP_INSECURE_COOKIES":      &c.InsecureCookies,
		"PP_WEBHOOK_ALLOW_PRIVATE": &c.WebhookPrivate,
	} {
		if *into, err = strconv.ParseBool(getenv(name, "false")); err != nil {
			return c, fmt.Errorf("%s: %w", name, err)
		}
	}
	if c.S3UseSSL, err = strconv.ParseBool(getenv("PP_S3_USE_SSL", "false")); err != nil {
		return c, fmt.Errorf("PP_S3_USE_SSL: %w", err)
	}
	if c.MaxUploadMB, err = strconv.ParseInt(getenv("PP_MAX_UPLOAD_MB", "100"), 10, 64); err != nil || c.MaxUploadMB <= 0 {
		return c, fmt.Errorf("PP_MAX_UPLOAD_MB must be a positive integer")
	}
	if c.MaxConcurrentUploads, err = strconv.Atoi(getenv("PP_MAX_CONCURRENT_UPLOADS", "8")); err != nil || c.MaxConcurrentUploads <= 0 {
		return c, fmt.Errorf("PP_MAX_CONCURRENT_UPLOADS must be a positive integer")
	}
	for _, v := range strings.Split(os.Getenv("PP_TRUSTED_PROXIES"), ",") {
		if v = strings.TrimSpace(v); v == "" {
			continue
		}
		pfx, err := netip.ParsePrefix(v)
		if err != nil {
			return c, fmt.Errorf("PP_TRUSTED_PROXIES: %q is not a CIDR prefix", v)
		}
		c.TrustedProxies = append(c.TrustedProxies, pfx)
	}
	for name, v := range map[string]string{
		"PP_DATABASE_URL":  c.DatabaseURL,
		"PP_S3_ENDPOINT":   c.S3Endpoint,
		"PP_S3_ACCESS_KEY": c.S3AccessKey,
		"PP_S3_SECRET_KEY": c.S3SecretKey,
	} {
		if v == "" {
			return c, fmt.Errorf("%s is required", name)
		}
	}
	return c, nil
}

func getenv(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}
