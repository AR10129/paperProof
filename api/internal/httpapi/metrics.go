package httpapi

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"paperproof/api/internal/store"
)

type metrics struct {
	registry *prometheus.Registry
	requests *prometheus.CounterVec
	duration *prometheus.HistogramVec
	uploads  *prometheus.CounterVec
	reviews  *prometheus.CounterVec
}

func newMetrics(reg *prometheus.Registry, db *store.DB) *metrics {
	m := &metrics{
		requests: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "pp_http_requests_total", Help: "HTTP requests by route and status code.",
		}, []string{"route", "code"}),
		duration: prometheus.NewHistogramVec(prometheus.HistogramOpts{
			Name: "pp_http_request_duration_seconds", Help: "HTTP request latency by route.",
			Buckets: prometheus.DefBuckets,
		}, []string{"route"}),
		uploads: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "pp_uploads_total", Help: "Upload outcomes (created, deduplicated, rejected_<code>).",
		}, []string{"result"}),
		reviews: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "pp_reviews_total", Help: "Review decisions (accept, edit, not_present, sign_off, conflict).",
		}, []string{"action"}),
	}
	reg.MustRegister(m.requests, m.duration, m.uploads, m.reviews, &statsCollector{db: db},
		prometheus.NewGoCollector(), prometheus.NewProcessCollector(prometheus.ProcessCollectorOpts{}))
	return m
}

// statsCollector counts what is waiting, in the database, each time Prometheus asks. All replicas of
// the api report the same numbers: aggregate with max, not sum.
type statsCollector struct{ db *store.DB }

var statsUp = prometheus.NewDesc("pp_stats_up", "1 when the waiting work could be counted.", nil, nil)

// statsDescs: the metrics of service_stats() (migration 9).
var statsDescs = map[string]*prometheus.Desc{
	"jobs_queued":         prometheus.NewDesc("pp_jobs_queued", "Jobs waiting for a worker.", []string{"type"}, nil),
	"jobs_running":        prometheus.NewDesc("pp_jobs_running", "Jobs being worked on.", []string{"type"}, nil),
	"oldest_job_seconds":  prometheus.NewDesc("pp_oldest_job_seconds", "How long the first job in the queue has been waiting.", []string{"type"}, nil),
	"documents_in_review": prometheus.NewDesc("pp_documents_in_review", "Documents waiting for a person.", nil, nil),
	"webhooks_waiting":    prometheus.NewDesc("pp_webhooks_waiting", "Webhooks not delivered yet.", nil, nil),
}

func (c *statsCollector) Describe(ch chan<- *prometheus.Desc) {
	ch <- statsUp
	for _, d := range statsDescs {
		ch <- d
	}
}

func (c *statsCollector) Collect(ch chan<- prometheus.Metric) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	type stat struct {
		Metric, Label string
		Value         float64
	}
	var stats []stat
	rows, err := c.db.Pool.Query(ctx, "SELECT metric, label, value FROM service_stats()")
	if err == nil {
		stats, err = pgx.CollectRows(rows, pgx.RowToStructByPos[stat])
	}
	if err != nil { // the other metrics still count
		ch <- prometheus.MustNewConstMetric(statsUp, prometheus.GaugeValue, 0)
		return
	}
	ch <- prometheus.MustNewConstMetric(statsUp, prometheus.GaugeValue, 1)
	for _, s := range stats {
		var labels []string
		if s.Label != "" {
			labels = []string{s.Label}
		}
		if d := statsDescs[s.Metric]; d != nil {
			ch <- prometheus.MustNewConstMetric(d, prometheus.GaugeValue, s.Value, labels...)
		}
	}
}
