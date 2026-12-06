#!/bin/sh
# Writes the S3 identity file from env (no secrets in the repo), then starts
# a single-node SeaweedFS with the S3 gateway on :8333.
set -eu
umask 077
cat > /tmp/s3.json <<JSON
{"identities":[{"name":"paperproof","credentials":[{"accessKey":"${S3_ACCESS_KEY}","secretKey":"${S3_SECRET_KEY}"}],
"actions":["Admin","Read","Write","List","Tagging"]}]}
JSON
exec weed server -dir=/data -ip.bind=0.0.0.0 -master.volumeSizeLimitMB=1024 -volume.max=0 \
  -s3 -s3.port=8333 -s3.config=/tmp/s3.json
