ARG POSTGIS_IMAGE=postgis/postgis:17-3.7@sha256:d09654ba11d2a091e220e561c32b17ad00b0858045bc29741e7bcedcd9c4ee60
FROM ${POSTGIS_IMAGE} AS vector-build
ARG PGVECTOR_COMMIT=f37c13f68b57d2c3472b2214fbcff699d6d34876
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential ca-certificates git postgresql-server-dev-17 \
    && git clone --depth 1 --branch v0.8.7 https://github.com/pgvector/pgvector.git /tmp/pgvector \
    && test "$(git -C /tmp/pgvector rev-parse HEAD)" = "$PGVECTOR_COMMIT" \
    && make -C /tmp/pgvector OPTFLAGS="" \
    && make -C /tmp/pgvector install

FROM ${POSTGIS_IMAGE}
COPY --from=vector-build /usr/lib/postgresql/17/lib/vector.so /usr/lib/postgresql/17/lib/vector.so
COPY --from=vector-build /usr/share/postgresql/17/extension/vector* /usr/share/postgresql/17/extension/
COPY docker/postgres/20-extensions.sql /docker-entrypoint-initdb.d/20-extensions.sql
