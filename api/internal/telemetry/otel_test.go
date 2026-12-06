package telemetry

import (
	"context"
	"testing"

	"go.opentelemetry.io/otel"
)

// Guards against semconv/SDK schema URL conflicts, which crash the service at startup.
func TestSetupAndTraceparent(t *testing.T) {
	shutdown, err := Setup(context.Background(), "test", "v0", false)
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = shutdown(context.Background()) }()
	ctx, span := otel.Tracer("t").Start(context.Background(), "s")
	defer span.End()
	if tp := Traceparent(ctx); len(tp) != 55 {
		t.Fatalf("traceparent %q", tp)
	}
}
