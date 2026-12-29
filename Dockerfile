# Copy uv from official image (version matches .tool-versions)
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv-source
FROM ghcr.io/intechcore/container-healthcheck:0.1.6@sha256:102b99c45ae846f37aa11f1926c8c2c8591345c214558c82c1c4322dd27ff8f3 AS healthcheck

# ---------------------------------------------------------------- Visio stage
# UBI has no libvisio and no emf2svg, so this stage builds them from the source packages of Debian 13, checked by
# their SHA-256: librevenge 0.0.5-3 and libvisio 0.1.7-1+deb13u1, the release weasyvsdx is tested with, and
# libemf2svg 1.1.0+ds-3 with libuemf 0.2.8+ds-3, which Debian builds apart from it. The orig tarballs of librevenge
# and libvisio are the upstream releases. Each source gets its Debian patches, among them the fix of CVE-2026-106535
# in libvisio, so the drawings stay as on Debian. snapshot.debian.org keeps a source after its next update.
# UBI has no boost-devel either: the headers of boost 1.83, the version of RHEL 10, come from its own release. The
# libraries the tools link come from UBI: their sonames go to /opt/visio/needed, which the rootfs stage installs by
# the capability of each.
FROM registry.access.redhat.com/ubi10/ubi:10.3-1797916092@sha256:ed981255cbea5a1bab30f599846805f28e16c15eb56a8c3d780978cf2fa0c552 AS visio
# hadolint ignore=DL3041
RUN dnf --assumeyes --setopt=install_weak_deps=0 install \
        binutils bzip2 cmake diffutils findutils fontconfig-devel freetype-devel gcc-c++ libicu-devel \
        libpng-devel libxml2-devel make patch perl-interpreter pkgconf-pkg-config tar xz zlib-ng-compat-devel && \
    dnf clean all
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ADD --checksum=sha256:6478edfe2f3305127cffe8caf73ea0176c53769f4bf1585be237eb30798c3b8e \
    https://archives.boost.io/release/1.83.0/source/boost_1_83_0.tar.bz2 /src/
ADD --checksum=sha256:5892ca6796f7a2a93d580832e907e849b19d980b40d326a283b18877ab6de0c5 \
    https://snapshot.debian.org/archive/debian/20230104T030543Z/pool/main/libr/librevenge/librevenge_0.0.5.orig.tar.bz2 /src/
ADD --checksum=sha256:c461ddc2dd02092a6e94a38940c7a0b7930c9642223692ff54491a714de4d97b \
    https://snapshot.debian.org/archive/debian/20230107T154344Z/pool/main/libr/librevenge/librevenge_0.0.5-3.debian.tar.xz /src/
ADD --checksum=sha256:8faf8df870cb27b09a787a1959d6c646faa44d0d8ab151883df408b7166bea4c \
    https://snapshot.debian.org/archive/debian/20190819T095315Z/pool/main/libv/libvisio/libvisio_0.1.7.orig.tar.xz /src/
ADD --checksum=sha256:97488c4307b67b610cc53f30e62b3b3698ea6a4642ba6e47575b18ed08ed5027 \
    https://snapshot.debian.org/archive/debian-security/20261118T211551Z/pool/updates/main/libv/libvisio/libvisio_0.1.7-1%2Bdeb13u1.debian.tar.xz /src/
ADD --checksum=sha256:b6048d559ee570f3b1b9c9a3fee14a94905e1292e07c43148494898242f420bd \
    https://snapshot.debian.org/archive/debian/20210816T091510Z/pool/main/libu/libuemf/libuemf_0.2.8%2Bds.orig.tar.xz /src/
ADD --checksum=sha256:79dc8abc37b1398b9e134a77af1f19fd77dbcb0c120c526f5713e5060b4b3efd \
    https://snapshot.debian.org/archive/debian/20210907T092512Z/pool/main/libu/libuemf/libuemf_0.2.8%2Bds-3.debian.tar.xz /src/
ADD --checksum=sha256:0f2c177c5a6858550a77bf8ba7bb95b994ccf636517b2a14a5d2d21f18dc0880 \
    https://snapshot.debian.org/archive/debian/20210818T085356Z/pool/main/libe/libemf2svg/libemf2svg_1.1.0%2Bds.orig.tar.xz /src/
ADD --checksum=sha256:64043cef2ebfa3c488aa9e2ffc8bb9ac1ea68597371990899dd89ffdf34d9c25 \
    https://snapshot.debian.org/archive/debian/20220404T205647Z/pool/main/libe/libemf2svg/libemf2svg_1.1.0%2Bds-3.debian.tar.xz /src/
WORKDIR /src
# Each source unpacks as dpkg-source does: the orig tarball, its debian directory, then the patches of its series.
# A patch that does not apply fails the build. boost is used by its headers alone and does not reach the image.
RUN mkdir -p /opt/boost/include && \
    tar xjf boost_1_83_0.tar.bz2 -C /opt/boost/include --strip-components=1 boost_1_83_0/boost && \
    for source in librevenge/0.0.5-3/librevenge-0.0.5 libvisio/0.1.7-1+deb13u1/libvisio-0.1.7 \
            libuemf/0.2.8+ds-3/libUEMF-0.2.8 libemf2svg/1.1.0+ds-3/libemf2svg-1.1.0; do \
        IFS=/ read -r package version directory <<< "${source}" && \
        tar xf "${package}_${version%-*}".orig.tar.* && \
        tar xf "${package}_${version}.debian.tar.xz" -C "${directory}" && \
        if [ -f "${directory}/debian/patches/series" ]; then \
            grep -v -e '^$' -e '^#' "${directory}/debian/patches/series" | while read -r diff; do \
                patch -d "${directory}" -p1 < "${directory}/debian/patches/${diff}" || exit 1; \
            done; \
        fi || exit 1; \
        echo "${directory}" >> /src/directories; \
    done
ENV PREFIX=/opt/visio \
    PKG_CONFIG_PATH=/opt/visio/lib/pkgconfig \
    CPPFLAGS="-I/opt/boost/include" \
    LDFLAGS="-L/opt/visio/lib -Wl,-rpath,/opt/visio/lib"
WORKDIR /src/librevenge-0.0.5
RUN ./configure --prefix="${PREFIX}" --disable-static --disable-tests --disable-werror --without-docs && \
    make -j"$(nproc)" && make install-strip
WORKDIR /src/libvisio-0.1.7
# The release ships the token table that gperf makes, and UBI has no gperf. make takes the shipped table because it is
# newer than its source. cmp fails the build if a patch changes the tokens, as the table would no longer match them.
RUN perl src/lib/gentoken.pl src/lib/tokens.txt /tmp/tokens.h src/lib/tokens.gperf && \
    cmp /tmp/tokens.h src/lib/tokens.h && \
    touch src/lib/tokens.h src/lib/tokenhash.h && \
    ./configure --prefix="${PREFIX}" --disable-static --disable-tests --disable-werror --without-docs && \
    make -j"$(nproc)" && make install-strip
# libuemf and libemf2svg ask for a CMake older than 3.5, which CMake 4 refuses without a policy minimum. Their
# Debian patches install the libraries to CMAKE_INSTALL_LIBDIR, which dh sets. libemf2svg links the system
# libuemf, which is /opt/visio here: it takes its C flags from the C++ flags, so both name the headers.
WORKDIR /src
RUN for project in libUEMF-0.2.8 libemf2svg-1.1.0; do \
        cmake -S "${project}" -B "${project}-build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
            -DCMAKE_INSTALL_PREFIX="${PREFIX}" -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_INSTALL_RPATH="${PREFIX}/lib" \
            -DCMAKE_C_FLAGS="-I${PREFIX}/include" -DCMAKE_CXX_FLAGS="-I${PREFIX}/include" && \
        cmake --build "${project}-build" -j"$(nproc)" && \
        cmake --install "${project}-build" --strip || exit 1; \
    done
# Only the tools weasyvsdx runs and their libraries stay: vsd2xhtml, vsd2raw, whose output places the text, and
# emf2svg-conv. Each source keeps its licenses, its Debian copyright file and its Debian patches, the changes to
# its source. The sonames the tools need from outside /opt/visio go to /opt/visio/needed.
# /sbom-root holds a dpkg database of the Debian binary packages these builds stand for, read from the changelog
# and the control file of each source, for the SBOM: a scan matches them against the Debian security data.
RUN find "${PREFIX}/bin" -type f ! -name vsd2xhtml ! -name vsd2raw ! -name emf2svg-conv -delete && \
    rm -rf "${PREFIX}/include" "${PREFIX}/lib/pkgconfig" "${PREFIX}/lib/cmake" "${PREFIX}/share" "${PREFIX}"/lib/*.la && \
    architecture="$(uname -m | sed 's/^x86_64$/amd64/; s/^aarch64$/arm64/')" && \
    mkdir -p /sbom-root/etc /sbom-root/var/lib/dpkg && \
    printf '%s\n' 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"' 'NAME="Debian GNU/Linux"' 'VERSION_ID="13"' \
        'VERSION_CODENAME=trixie' 'ID=debian' > /sbom-root/etc/os-release && \
    while read -r directory; do \
        source="$(sed -n '1s/ .*//p' "${directory}/debian/changelog")" && \
        version="$(sed -n '1s/^[^(]*(\([^)]*\)).*/\1/p' "${directory}/debian/changelog")" && \
        licenses="${PREFIX}/licenses/${source}-${version%-*}" && \
        mkdir -p "${licenses}" && \
        find "${directory}" -maxdepth 1 -type f \( -name 'COPYING*' -o -name 'LICENSE*' \) -exec cp {} "${licenses}/" \; && \
        cp "${directory}/debian/copyright" "${licenses}/copyright" && \
        if [ -d "${directory}/debian/patches" ]; then cp -r "${directory}/debian/patches" "${licenses}/patches"; fi && \
        sed -n 's/^Package: //p' "${directory}/debian/control" | grep -v -e '-dev$' -e '-doc$' | while read -r binary; do \
            mkdir -p "/sbom-root/usr/share/doc/${binary}" && \
            cp "${directory}/debian/copyright" "/sbom-root/usr/share/doc/${binary}/copyright" && \
            printf '%s\n' "Package: ${binary}" 'Status: install ok installed' "Architecture: ${architecture}" \
                "Source: ${source}" "Version: ${version}" \
                "Description: ${binary} built from the Debian source package on UBI 10" '' >> /sbom-root/var/lib/dpkg/status; \
        done || exit 1; \
    done < /src/directories && \
    ls "${PREFIX}/lib" > /tmp/own-libraries && \
    readelf --dynamic "${PREFIX}"/bin/* "${PREFIX}"/lib/*.so.*.* | sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p' | sort -u | \
        grep -vxF -f /tmp/own-libraries > "${PREFIX}/needed" && \
    "${PREFIX}/bin/vsd2xhtml" --version && "${PREFIX}/bin/emf2svg-conv" --version

# ---------------------------------------------------------------- fonts stage
# The fonts of the Debian image and the fontconfig rules which choose among them, so the PDFs come out as
# they did on Debian. UBI has few of these fonts: Noto CJK, Unifont, Symbola, Carlito, Caladea and others are
# missing. Carlito and Caladea replace the Calibri and Cambria Visio drawings ask for. Symbola draws the
# symbols Word documents take from Wingdings and Symbol. The fontconfig package of UBI requires
# default-fonts-core-sans, whose Noto Sans would take sans-serif from DejaVu Sans: the rules reject the fonts
# of that package, which stay installed so that no file of an rpm package changes.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS fonts
# hadolint ignore=DL3008
RUN apt-get update && \
    apt-get --yes --no-install-recommends install \
    fontconfig \
    fonts-crosextra-caladea \
    fonts-crosextra-carlito \
    fonts-dejavu \
    fonts-freefont-ttf \
    fonts-ipafont-gothic \
    fonts-liberation \
    fonts-noto-cjk \
    fonts-noto-cjk-extra \
    fonts-noto-color-emoji \
    fonts-symbola \
    fonts-tlwg-loma-otf \
    fonts-unifont \
    fonts-wqy-zenhei

# The packages which own a file under the font directories, their copyright files, a dpkg database of these
# packages alone for the SBOM, and the active fontconfig rules, with fonts.conf including them by an absolute
# path for FONTCONFIG_FILE. A font linked through /etc/alternatives is linked to its file, the runtime has no
# alternatives.
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN dpkg-query --search '/etc/fonts/*' '/usr/share/fonts/*' '/usr/share/fontconfig/*' | cut -d: -f1 | tr ',' '\n' | \
        tr -d ' ' | sort -u > /font-packages && \
    test -s /font-packages && \
    mkdir -p /licenses /sbom-root/etc /sbom-root/var/lib/dpkg && \
    cp /etc/os-release /sbom-root/etc/os-release && \
    xargs dpkg-query --status < /font-packages > /sbom-root/var/lib/dpkg/status && \
    while read -r package; do \
        mkdir -p "/licenses/${package}" "/sbom-root/usr/share/doc/${package}" && \
        cp "/usr/share/doc/${package}/copyright" "/licenses/${package}/" && \
        cp "/usr/share/doc/${package}/copyright" "/sbom-root/usr/share/doc/${package}/"; \
    done < /font-packages && \
    mkdir -p /fontconfig/conf.d && \
    cp --dereference /etc/fonts/conf.d/*.conf /fontconfig/conf.d/ && \
    printf '%s\n' '<?xml version="1.0"?>' '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">' '<fontconfig>' \
        '  <selectfont><rejectfont>' \
        '    <glob>/usr/share/fonts/google-noto-vf/*</glob>' '    <glob>/usr/share/fonts/redhat-vf/*</glob>' \
        '  </rejectfont></selectfont>' '</fontconfig>' > /fontconfig/conf.d/01-reject-ubi-fonts.conf && \
    sed 's#<include ignore_missing="yes">conf.d</include>#<include ignore_missing="yes">/opt/weasyprint/fontconfig/conf.d</include>#' \
        /etc/fonts/fonts.conf > /fontconfig/fonts.conf && \
    grep -q '/opt/weasyprint/fontconfig/conf.d' /fontconfig/fonts.conf && \
    find /usr/share/fonts -lname '/etc/alternatives/*' -exec sh -c 'ln -sf "$(readlink -f "$1")" "$1"' sh {} \;

# CycloneDX SBOMs with Debian purls and licenses, which the rpm database of the final image does not know: the font
# packages, and the Debian packages the Visio stage builds from their sources.
FROM anchore/syft:v1.58.0@sha256:1be4f32a53fdf0e20751603b88a26853044648089a017cc5cad7f5778a9fda03 AS sbom
ENV SYFT_FILE_METADATA_SELECTION=none
COPY --from=fonts /sbom-root /fonts-sbom-root
COPY --from=visio /sbom-root /visio-sbom-root
RUN ["/syft", "scan", "dir:/fonts-sbom-root", "--select-catalogers", "dpkg", "--source-name", "debian-fonts", "-o", "cyclonedx-json=/tmp/debian-fonts.cdx.json"]
# The syft image has no shell: each scan is a RUN of its own
# hadolint ignore=DL3059
RUN ["/syft", "scan", "dir:/visio-sbom-root", "--select-catalogers", "dpkg", "--source-name", "visio-tools", "-o", "cyclonedx-json=/tmp/visio-tools.cdx.json"]

# ---------------------------------------------------------------- rootfs stage
# The runtime is UBI micro: bash and coreutils, but no package manager. Its root filesystem is filled here with
# dnf --installroot from the full UBI image, so the rpm database of the runtime lists every package, and dnf,
# microdnf and rpm stay out of it. Pango for WeasyPrint, with HarfBuzz, whose package carries
# libharfbuzz-subset, fontconfig for fc-cache, and the libraries the Visio tools link, by their soname.
# ca-certificates is the trust store of the HTTPS resources a document loads: UBI micro has none.
# The packages of UBI micro are upgraded first: the digest pins only the start, the fixes of the repository apply.
FROM registry.access.redhat.com/ubi10/ubi-micro:10.3-1797495513@sha256:1521ee33ad17174d49e378027232eaf0ca114288e4db3a1d9e6a1a73febfd805 AS micro
FROM registry.access.redhat.com/ubi10/ubi:10.3-1797916092@sha256:ed981255cbea5a1bab30f599846805f28e16c15eb56a8c3d780978cf2fa0c552 AS rootfs
COPY --from=micro / /rootfs
COPY --from=visio /opt/visio /rootfs/opt/visio
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
# hadolint ignore=DL3041
RUN mapfile -t needed < <(sed 's/$/()(64bit)/' /rootfs/opt/visio/needed) && \
    dnf --assumeyes --installroot=/rootfs --releasever=10 --nodocs upgrade && \
    dnf --assumeyes --installroot=/rootfs --releasever=10 --setopt=install_weak_deps=0 --nodocs install \
        ca-certificates fontconfig harfbuzz pango "${needed[@]}" && \
    dnf --installroot=/rootfs clean all && \
    rm -rf /rootfs/var/cache/dnf /rootfs/var/log/dnf* && \
    useradd --root /rootfs --uid 1000 --user-group --create-home --shell /bin/bash appuser && \
    ln -s /opt/visio/bin/vsd2xhtml /opt/visio/bin/vsd2raw /opt/visio/bin/emf2svg-conv /rootfs/usr/local/bin/ && \
    mkdir -p /rootfs/usr/share/doc && \
    mv /rootfs/opt/visio/licenses/* /rootfs/usr/share/doc/ && \
    rmdir /rootfs/opt/visio/licenses

# ---------------------------------------------------------------- python stage
# Python and the venv are installed where awk and the other tools exist, at the paths the runtime uses.
FROM registry.access.redhat.com/ubi10/ubi:10.3-1797916092@sha256:ed981255cbea5a1bab30f599846805f28e16c15eb56a8c3d780978cf2fa0c552 AS python
COPY --from=uv-source /uv /usr/local/bin/uv
WORKDIR /opt/weasyprint
COPY .tool-versions pyproject.toml uv.lock ./
# Install Python via uv to /opt/python (version from .tool-versions file).
# pip comes with it, and nothing in the image uses it: uv installs the packages.
# Removed here, so the scanners do not report the packages it vendors.
ENV UV_PYTHON_INSTALL_DIR=/opt/python
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN PYTHON_VERSION=$(awk '/^python / {print $2}' .tool-versions) && \
    uv python install --no-cache "${PYTHON_VERSION}" && \
    rm -rf /opt/python/*/lib/python3.*/site-packages/pip* /opt/python/*/lib/python3.*/ensurepip/_bundled /opt/python/*/bin/pip*
# The image has no compiler, so every package installs from a wheel: --no-build
# fails the build on a package without one for this Python. --no-cache keeps the
# downloads out of the image, the venv holds what runs.
RUN uv sync --frozen --no-dev --no-install-project --no-build --no-cache

# Replace the German hyphenation dictionaries bundled with Pyphen (LibreOffice
# patterns, frozen at 2017-01-12) with the newer dehyph-exptl patterns
# (dehyphn-x 2024-02-28). These fix single-letter mis-hyphenation such as
# "Über-g-ang" -> "Über-gang" and cover reformed orthography for DE/AT/CH.
# The same reformed pattern set is used for de_DE, de_AT and de_CH. The MIT
# notice is shipped alongside the data (dehyph-exptl requires it to travel with
# redistributed copies, which the image is).
COPY dictionaries/hyph_de_dehyphn-x-2024-02-28.dic dictionaries/LICENSE.dehyph-exptl /opt/weasyprint/dictionaries/
RUN DICT_DIR="$(.venv/bin/python -c 'import os, pyphen; print(os.path.dirname(str(pyphen.LANGUAGES["de_DE"])))')" && \
    for region in DE AT CH; do cp dictionaries/hyph_de_dehyphn-x-2024-02-28.dic "${DICT_DIR}/hyph_de_${region}.dic"; done

# Selawik, the open fallback Microsoft made for Segoe UI, which Visio drawings ask for. Neither Debian nor UBI
# has a package of it: the release of microsoft/Selawik, checked by its SHA-256. Its fonts carry no license
# text, which the SIL Open Font License asks to travel with each copy, so LICENSE.txt of the 1.01 tag goes along.
ADD --checksum=sha256:3f62c51e05e3b5a1e6241cf92a371f0be2ea1183aa87b30718bbd40832a8d423 \
    https://github.com/microsoft/Selawik/releases/download/1.01/Selawik_Release.zip /tmp/selawik.zip
COPY licenses/LICENSE.selawik /selawik/LICENSE.txt
RUN .venv/bin/python -c "import zipfile; archive = zipfile.ZipFile('/tmp/selawik.zip'); archive.extractall('/selawik', [name for name in archive.namelist() if name.endswith('.ttf')])" && \
    chmod 644 /selawik/LICENSE.txt

# -------------------------------------------------------------- runtime stage
# Red Hat backports fixes into the releases of RHEL 10, so the scanners report no high or critical finding
# where Debian keeps unfixed ones in the libraries the service loads. The runtime has no package manager.
FROM scratch
COPY --from=rootfs /rootfs /

# The fonts of the Debian image, their copyright files and their SBOM. No rpm package owns these paths.
# FONTCONFIG_FILE selects Debian's rules.
COPY --from=fonts /usr/share/fonts /usr/share/fonts
COPY --from=fonts /licenses /usr/share/doc
COPY --from=sbom /tmp/debian-fonts.cdx.json /tmp/visio-tools.cdx.json /usr/share/doc/
COPY --from=fonts /fontconfig /opt/weasyprint/fontconfig
COPY --from=python /selawik /usr/local/share/fonts/selawik
ENV FONTCONFIG_FILE=/opt/weasyprint/fontconfig/fonts.conf

ARG APP_IMAGE_VERSION=0.0.0
ENV WORKING_DIR="/opt/weasyprint" \
    WEASYPRINT_SERVICE_VERSION=${APP_IMAGE_VERSION} \
    PORT=9080 \
    METRICS_PORT=9180 \
    LOG_LEVEL=INFO

WORKDIR ${WORKING_DIR}

# Python and the venv the python stage built with uv. The runtime has no uv: the venv is first in PATH.
COPY --from=python /opt/python /opt/python
COPY --from=python /opt/weasyprint/.venv /opt/weasyprint/.venv
COPY --from=python /opt/weasyprint/dictionaries /opt/weasyprint/dictionaries

# Create and configure logging directory (owned by appuser), and the build timestamp
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN mkdir -p ${WORKING_DIR}/logs /tmp/strictdoc && \
    chown 1000:1000 ${WORKING_DIR}/logs /tmp/strictdoc && \
    chmod 777 ${WORKING_DIR}/logs && \
    date -u +'%Y-%m-%dT%H:%M:%SZ' > "${WORKING_DIR}/.build_timestamp"

# Copy application code and resources (owned by appuser for potential runtime writes)
COPY --chown=1000:1000 ./app/*.py ${WORKING_DIR}/app/
COPY --chown=1000:1000 ./app/static/ ${WORKING_DIR}/app/static/
COPY --chown=1000:1000 ./app/resources/ ${WORKING_DIR}/app/resources/
COPY --chown=1000:1000 ./entrypoint.sh ${WORKING_DIR}/entrypoint.sh
COPY --from=healthcheck /container-healthcheck /usr/local/bin/container-healthcheck
RUN chmod +x ${WORKING_DIR}/entrypoint.sh

# Add venv to PATH
ENV PATH="/opt/weasyprint/.venv/bin:$PATH" \
    PYTHONPATH=${WORKING_DIR}

# Verify WeasyPrint, the fonts of Visio drawings and libvisio
RUN weasyprint --version && \
    fc-cache --force && \
    test -n "$(fc-list Selawik)" && test -n "$(fc-list Carlito)" && \
    test "$(vsd2xhtml --version)" = "vsd2xhtml 0.1.7"

# Switch to non-root user (numeric uid:gid of appuser, resolvable by any host)
USER 1000:1000

EXPOSE ${PORT}
EXPOSE ${METRICS_PORT}

# Asks /health on PORT. Over TLS it verifies the server with TLS_CERT_FILE, and shows the client certificate of
# TLS_HEALTHCHECK_CERT_FILE where there is one.
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=3 \
    CMD ["container-healthcheck"]

ENTRYPOINT ["./entrypoint.sh"]

# Security and metadata labels
LABEL maintainer="SBB Polarion Team <polarion-opensource@sbb.ch>" \
      org.opencontainers.image.title="WeasyPrint Service (UBI)" \
      org.opencontainers.image.description="API service for WeasyPrint document processing" \
      org.opencontainers.image.vendor="SBB" \
      org.opencontainers.image.security.caps.drop="ALL" \
      org.opencontainers.image.security.no-new-privileges="true"
