# The oracle image: reference binaries only, on the unchanged Ubuntu digest
# and snapshot. Package and binary inventories remain exact pins.
FROM docker.io/library/ubuntu:24.04@sha256:534baea6a22c03a63003dbc8dbe78fe34bc0d7e595d9a9dc9834884ff530eb55
ARG SNAPSHOT=20261101T000000Z
ARG BUILD_CPUS=0
ENV DEBIAN_FRONTEND=noninteractive
# Trust is local data, verified twice before extraction. No package or index
# is fetched until both live sources have become snapshot sources.
COPY ci/bootstrap /pins/bootstrap
COPY ci/apt-retry /pins/apt-retry
# Two bounded fetch ladders: snapshot indexes (240 s) and packages (900 s),
# each five attempts, 30 s kill allowance and 30+60+90+120 s pauses.
# Worst case: (5*270+300) + (5*930+300) = 6600 s (110 min).
# The existing CI budget is retained. A mirror exhaustion remains exit 75.
RUN taskset -c "$BUILD_CPUS" sh -eu -c '\
    sh /pins/bootstrap/unpack /pins/bootstrap /pins/bootstrap-ca; \
    mkdir -p /etc/ssl/certs; \
    find /pins/bootstrap-ca/usr/share/ca-certificates -name "*.crt" -type f -exec cat {} + > /etc/ssl/certs/ca-certificates.crt; \
    test -s /etc/ssl/certs/ca-certificates.crt; \
    apt="apt-get -o Acquire::Retries=5 -o Acquire::http::Timeout=30 -o Acquire::https::Timeout=30"; \
    sed -i -e "s#http://archive.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           -e "s#http://security.ubuntu.com/ubuntu/#https://snapshot.ubuntu.com/ubuntu/${SNAPSHOT}/#" \
           /etc/apt/sources.list.d/ubuntu.sources; \
    sh /pins/apt-retry 5 timeout --kill-after=30 240 $apt -o APT::Update::Error-Mode=any update; \
    packages="ca-certificates xterm xvfb xfonts-base tmux ncurses-bin ncurses-term python3 curl git gcc libc6-dev procps util-linux"; \
    sh /pins/apt-retry 5 timeout --kill-after=30 900 $apt install --download-only -y --no-install-recommends --allow-downgrades $packages; \
    $apt install --no-download -y --no-install-recommends --allow-downgrades $packages; \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb /pins; \
    dpkg-query -W -f "\${Package}=\${Version}\n" | sort > /opt/oracle-packages.txt; \
    for tool in xterm tmux Xvfb infocmp; do \
        path=$(readlink -f "$(command -v "$tool")"); \
        case $tool in xterm) version=$(xterm -version) ;; tmux) version=$(tmux -V) ;; \
            Xvfb) version=$(dpkg-query -W -f "xvfb \${Version}" xvfb) ;; \
            infocmp) version=$(infocmp -V) ;; esac; \
        echo "$tool|$version|$(sha256sum "$path" | cut -d" " -f1)|$path"; \
    done > /opt/oracle-binaries.txt'
ENV LC_ALL=C.UTF-8
WORKDIR /work

RUN printf 'deb http://archive.ubuntu.com/ubuntu noble main\n' > /etc/apt/sources.list.d/live.list && apt-get update
