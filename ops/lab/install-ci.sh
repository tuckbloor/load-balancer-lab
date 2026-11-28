#!/bin/bash
set -Eeuo pipefail

mkdir -p .github/workflows

cat > .github/workflows/lab-release.yml <<'YAML'
name: Build Immutable Release

on:
  workflow_dispatch:

permissions:
  contents: read
  packages: write

jobs:
  build-release:
    if: github.ref == 'refs/heads/main'
    runs-on: ubuntu-latest
    timeout-minutes: 40

    steps:
      - name: Checkout
        uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683

      - name: Build PHP base image
        run: |
          docker build \
            -f docker/php/Dockerfile \
            -t load-balancer-lab-php:1.0.0 .

      - name: Build release images
        run: |
          docker build \
            -f ops/lab/Production.Dockerfile \
            -t lab-release-php:${GITHUB_SHA} .

          docker build \
            -f ops/lab/ProductionNginx.Dockerfile \
            --build-arg APP_IMAGE=lab-release-php:${GITHUB_SHA} \
            -t lab-release-nginx:${GITHUB_SHA} .

      - name: Verify release image
        run: |
          docker run --rm --network none \
            lab-release-php:${GITHUB_SHA} \
            php -r 'require "vendor/autoload.php"; if (!is_file("public/build/manifest.json") || is_file(".env")) exit(1);'

      - name: Publish release
        env:
          GHCR_TOKEN: ${{ secrets.GITHUB_TOKEN }}

        run: |
          set -euo pipefail

          owner=${GITHUB_REPOSITORY_OWNER,,}

          printf '%s' "$GHCR_TOKEN" |
            docker login ghcr.io \
              -u "$GITHUB_ACTOR" \
              --password-stdin

          for component in php nginx; do

            image="ghcr.io/$owner/load-balancer-lab-$component:$GITHUB_SHA"

            docker tag \
              "lab-release-$component:$GITHUB_SHA" \
              "$image"

            docker push "$image"

          done

          docker logout ghcr.io
YAML

echo "GitHub immutable release workflow created."
