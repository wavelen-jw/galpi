# 한글 OCR 설치와 운영

갈피의 기본값은 CPU에서 실행하는 한국어 PaddleOCR v5다. 일반 PDF에서는 문자층을 먼저 사용한다. 글자가 없는 쪽과 PNG·JPEG·WEBP, 문자층과 큰 이미지가 함께 있는 PDF 쪽에서 인식을 시도한다. pdfimages가 보고한 이미지 한 장의 인쇄 면적이 8제곱인치 이상이면 혼합 쪽으로 본다. 작은 삽화·분할 이미지나 크기를 알 수 없는 경우에는 누락될 수 있다. 문자 인식 결과와 표 좌표는 추정치다.

## 인터넷이 연결된 준비 기기

Linux x86-64, Python 3.12 기준으로 저장소 루트에서 실행한다. 서비스 서버는 모델을 자동 다운로드하지 않는다. 아래 파일과 [설치 안내](INSTALL.md)의 Poppler 패키지도 함께 준비한다.

```bash
set -eu
mkdir -p .models/ocr output/ocr-wheels
python3 -m pip download --only-binary=:all: -d output/ocr-wheels --require-hashes -r ci/wheels/ocr.txt
curl -fLsS https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/korean_PP-OCRv5_rec_mobile.onnx -o .models/ocr/ko.onnx
curl -fLsS https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/RT-DETR-L_wired_table_cell_det_infer.tar -o output/table.tar
tar -xf output/table.tar -C .models/ocr --strip-components=2 ./RT-DETR-L_wired_table_cell_det_infer/inference.json ./RT-DETR-L_wired_table_cell_det_infer/inference.pdiparams
sha256sum -c docs/ocr-models.sha256
```

## 폐쇄망 서버

위에서 준비한 .models/ocr와 output/ocr-wheels를 같은 상대 경로에 두고 다음을 실행한다. 가중치와 가상환경은 Git에 포함되지 않는다.

```bash
sha256sum -c docs/ocr-models.sha256
python3 -m venv .venv-ocr
.venv-ocr/bin/python -m pip install --no-index --find-links=output/ocr-wheels --require-hashes -r ci/wheels/ocr.txt
.venv-ocr/bin/python -m pip check
```

갈피 웹 프로세스는 첫 인식 시 전용 프로세스 하나를 띄우고 재사용한다. PP-OCRv6 small 검출기와 한국어 v5 모바일 인식기를 결합한다. 격자 후보가 4개 이상이면 PP-StructureV3의 유선 표 셀 검출기 RT-DETR-L을 추가로 불러온다. 이 구성은 문서 레이아웃 전체 복원이나 병합 범위 확정을 수행하지 않는다. 표 모델 실패 시 선을 기준으로 셀을 추정한다. 한국어 v5를 사용할 수 없으면 인식 불가 상태를 표시한다. 첨부 안내에서 실제 사용한 경로를 확인한다.

| 환경변수 | 설정 |
|---|---|
| GALPI_OCR_DEVICE | 기본 cpu, cuda로 문자 검출 및 인식 가속 요청. 표 검출은 CPU 유지 |
| GALPI_OCR_THREADS | 기본 1, 최대 4. 각 프로세스의 추론 스레드 설정 |
| GALPI_OCR_CPUS | 선택 사항. 예를 들어 2,3을 지정하면 해당 논리 CPU에만 인식 프로세스를 배정. 서버가 허용한 번호 사용 |
| GALPI_OCR_PYTHON | 전용 Python 실행 파일. 기본 .venv-ocr/bin/python |
| GALPI_OCR_MODEL | ko.onnx 절대 경로. 같은 디렉터리에 표 모델도 배치 |

GPU 전환은 별도 OCR 환경에서 requirements-ocr.txt의 onnxruntime 행을 호환되는 onnxruntime-gpu 버전으로 대체하고 CUDA·cuDNN을 준비한다. CPU와 GPU 배포판을 동일 환경에 겹쳐 설치하지 않는다. GALPI_OCR_PYTHON과 GALPI_OCR_DEVICE=cuda를 지정해 재시작한다. CUDAExecutionProvider가 실제로 선택되지 않으면 CPU로 전환한다. GPU 실장비에서 지연과 메모리, 결과 일치 여부를 별도 확인한다.

웹 프로세스 수만큼 모델이 상주할 수 있다. 단일 프로세스에서 인식은 한 번에 한 쪽, 전처리 포함 동시 2개, 동기 처리 한 번에 20장·180초를 상한으로 삼는다. 한 쪽의 추론 제한은 35초다. ZIP은 전체에 예산을 공유한다. 대량 첨부는 프록시와 클라이언트의 업로드 시간 제한도 점검한다. 기존 색인의 일괄 변경은 수행하지 않는다.

## 업무공간에 직접 올린 PDF

첫 OCR 대상 쪽과 문자층을 우선 처리한다. 남은 쪽 번호는 기존 저장소에 기록하고 파일별로 한 쪽씩 순환한다. 비정상 종료 시 처리 중이던 쪽은 최대 150초 뒤 다시 가져간다. 쪽 번호와 문단 위치로 순서를 확인한다. 인용 번호는 그대로 유지하므로 뒤늦게 인식한 쪽의 인용 번호는 문서 순서와 다를 수 있다. 이미 전송한 질문은 자동으로 다시 보내지 않는다.

파일 상세에서 남은 쪽과 인식에 실패한 쪽을 확인한다. 실패한 쪽만 다시 읽거나 같은 파일을 다시 첨부할 수 있다. 기존 인식 불가 또는 구형 엔진으로 표시된 최신 허용 파일은 재첨부할 때 새 판본으로 추출할 수 있다. 과거 정상 처리로 분류된 혼합 PDF는 자동 재처리하지 않는다. 추정 표 셀은 출처에서 원본 이미지와 함께 확인한다. 병합 관계와 숫자 인식은 보장되지 않는다.
