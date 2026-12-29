# 구성 요소와 권리 고지

커리어룸의 자체 코드·스킬·문서는 [Apache-2.0](LICENSE)을 적용합니다.
기여 코드에는 원래 권리 고지를 유지합니다. 외부 구성 요소의 라이선스를 이 라이선스로 바꾸지 않습니다.

## 소스와 화면

- 앱은 Python 표준 라이브러리와 일반 JavaScript, 업데이트 서명 검증용 cryptography를 사용합니다. 웹 프레임워크나 외부 웹 글꼴을 포함하지 않습니다. 화면 글꼴은 사용자의 운영체제에서 읽습니다.
- `static/art/`의 WebP 그림은 이 프로젝트 작업 중 AI로 생성한 UI 삽화입니다. `career-archive-v1.webp`와 `career-connections-v1.webp`는 2026-10-18 내장 이미지 생성 도구로 제작한 폴더·근거 연결 삽화입니다. 인물 사진이나 개인 문서를 사용하지 않습니다. AI 결과물의 독점적 저작권이나 제3자 권리 비침해를 보장하지 않습니다.
- `docs/images/`의 PNG는 합성 인물·가상 회사·미리 작성한 지원서를 사용한 앱 화면입니다.
- 프로젝트에서 제작한 삽화와 가상 화면은 권리자가 허용할 수 있는 범위에서 프로젝트의 Apache-2.0 조건으로 함께 제공합니다. 외부 상표와 글꼴은 각 권리자의 조건을 따릅니다.
- OpenAI·Codex·GitHub 등 외부 제품의 상표와 서비스 약관은 해당 권리자가 관리합니다. 앱은 그 제품의 실행 파일·로그인 자료를 배포하지 않습니다.
- 외부 프로젝트 조사 결과를 참조한 것과 해당 소스를 배포하는 것은 다릅니다. 이번 허용 목록에는 외부 프로젝트의 소스 복사본을 포함하지 않습니다.

## 네이티브 배포본

네이티브 ZIP에는 프로젝트의 LICENSE·NOTICE·이 문서와 `THIRD_PARTY_LICENSES.txt`를 넣습니다.
후자는 빌드 환경의 Python·패키징 도구 고지와 아래 런타임 라이선스 원문을 포함합니다.
Python·Tcl/Tk·OpenSSL 등 외부 런타임은 수정하지 않고 번들합니다.

| 구성 요소 | 라이선스·참고 |
|---|---|
| Python | [PSF 라이선스 및 포함 소프트웨어 고지](https://docs.python.org/3/license.html). [3.14 고지 원문](licenses/CPYTHON-3.14-NOTICES.txt)과 설치본 고지를 함께 보존합니다. 실제 빌드 버전은 검증 기록에 남깁니다. |
| PyInstaller | [GPL-2.0 예외·일부 Apache-2.0](https://pyinstaller.org/en/stable/license.html). 생성된 상용 앱은 앱과 의존성의 라이선스로 배포할 수 있습니다. |
| cryptography 48.0.0 | [Apache-2.0 또는 BSD-3-Clause](https://github.com/pyca/cryptography/blob/48.0.0/LICENSE). 설치된 공식 배포본의 LICENSE·LICENSE.APACHE·LICENSE.BSD 원문을 [보존](licenses/CRYPTOGRAPHY.txt)합니다. 네이티브 빌드는 설치본 라이선스를 직접 읽어 THIRD_PARTY_LICENSES.txt에 포함합니다. Rust/OpenSSL 검증 구현을 번들하며 자체 암호 구현을 사용하지 않습니다. |
| Tcl/Tk 8.6 | [Tcl](https://github.com/tcltk/tcl/blob/core-8-6-branch/license.terms), [Tk](https://github.com/tcltk/tk/blob/core-8-6-branch/license.terms) 고지 보존 |
| OpenSSL 3 | [Apache-2.0](https://github.com/openssl/openssl/blob/openssl-3.5/LICENSE.txt) |
| libffi | [MIT 계열](https://github.com/libffi/libffi/blob/master/LICENSE) |
| zlib | [zlib 라이선스](https://github.com/madler/zlib/blob/master/LICENSE) |
| bzip2 | [bzip2 1.0.8 라이선스 원문](licenses/BZIP2.txt). 출처: [공식 안정 배포본](https://sourceware.org/bzip2/downloads.html) |
| Expat | [MIT](https://github.com/libexpat/libexpat/blob/master/expat/COPYING) |
| SQLite | [Public domain](https://sqlite.org/copyright.html) |
| Zstandard | [BSD-3-Clause 원문](licenses/ZSTD.txt). Python 바인딩·mimalloc·Unicode 등 포함 고지는 Python 고지 원문을 함께 보존합니다. |
| Microsoft Visual C++ runtime | 재배포 DLL은 ZIP에서 제외합니다. 필요한 경우 사용자가 [Microsoft 공식 x64 런타임](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)을 설치합니다. 해당 라이선스는 Microsoft가 제공합니다. |

배포본의 런타임 구성은 OS와 Python 빌드에 따라 다릅니다. 빌드를 바꾸거나 구성 요소를 추가하면
ZIP 목록과 적용 고지를 다시 확인해야 합니다. 이 목록이 모든 향후 의존성의 사용 허가를 대신하지는 않습니다.

별도 스킬 ZIP에는 cryptography 바이너리를 포함하지 않습니다. 일반 helper는 Python 표준
라이브러리만 사용하며 업데이트 검증을 사용할 환경에만 `python -m pip install cryptography==48.0.0`이
필요합니다. 빌드 출력과 START.md에 같은 설치 명령을 안내합니다. 업데이트 ZIP 생성에도 이
의존성이 필요하며 외부 PEM Ed25519 개인키를 사용합니다. 운영 키를 생성하거나 배포본에 넣지 않습니다.
신뢰 공개키가 아직 설정되지 않은 상태에서 일반 서명 빌드는 실패합니다.
`--allow-untrusted-test-key`는 합성 시험용이며 결과 상태는 `test_only_not_for_distribution`입니다.

## 경험 지도 스타일

경험 지도 CSS는 Tailwind CSS 4.3.3과 공식 CLI를 개발 시에만 사용해 컴파일했습니다. 실행할 때 Node.js·CDN을 사용하지 않습니다. 전역 Preflight는 포함하지 않으며 빌드 입력·잠금 파일은 `ui/`에 있습니다. [MIT 고지 원문](licenses/TAILWIND-CSS.txt)을 다음과 같이 보존합니다.

```text
MIT License

Copyright (c) Tailwind Labs, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
