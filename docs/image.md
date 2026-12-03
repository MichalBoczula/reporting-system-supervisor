# Build and release

CI builds the image and smoke-tests it on every PR. A push to main publishes the tested local image to GHCR using its commit SHA. The image-reference artifact records the registry digest and source commit for Terraform promotion.

This is a package runtime image. Its default command reports the installed distribution. The service or worker entrypoint and readiness probe belong to the implementation ticket. Use the baseline image for build verification only.

The specialist-integration CI job installs the Sales v0.1.0 wheel using an exact version and SHA-256 from integration/sales-wheel.txt. It prefers the corresponding GitHub Release. Before the initial main release exists, it uses the reviewed candidate wheel in the pinned Sales CI artifact. Replacing the pin requires reviewing the upstream version and checksum together.
