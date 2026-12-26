"""Synthetic December service improvements, written directly by the pinned Onedit engine.

Run python -m scripts.galpi_collection_report_samples DIRECTORY after the web build.
The request, 47 replies and first agency's correction are independent HWPX exports.
"""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from galpi.onedit import weekly
from galpi.onedit.assets import Config


TITLE = "2026년 12월 민원 처리 개선 실적"
_LABELS = ("기관명", "처리 건수 (필수)", "절감 시간 (필수)", "사례명", "개선 내용", "남은 과제", "후속 조치")


@dataclass(frozen=True)
class Case:
    name: str
    case: str
    method: str
    count: int
    hours: int
    issue: str
    action: str

    def cells(self):
        return (self.name, f"{self.count}건", f"{self.hours}시간", self.case, self.method, self.issue, self.action)


# Common measures are the number of processed cases and total staff hours saved.
# Names, descriptions and results are fictional. No addresses belong to a real mailbox.
_CASES = (
    Case("가람시", "전입 신고 진행 알림", "단계별 문자로 처리 문의 감소", 1260, 420, "발송 실패 건 확인 지연", "미수신자에게 전화 안내"),
    Case("솔내군", "농지 등록 서류 점검", "접수 전 지목과 면적을 대조", 180, 90, "종이대장 조회 지연", "읍면별 대장 전산화"),
    Case("별빛구", "복지 신청 서류 간소화", "동의 후 소득증명 공동 조회", 720, 360, "대리인 동의 확인 필요", "위임장 안내문 배포"),
    Case("은결시", "건축 허가 사전 검토", "부서별 보완 요구를 모아 통지", 135, 270, "소방 협의 회신 지연", "주간 합동 검토회의 운영"),
    Case("산들군", "순회 민원 창구", "장날에 신분증 재발급 접수", 64, 16, "산간 마을 이동 부담", "외곽 마을 순회일 추가"),
    Case("물새구", "주차 단속 이의신청", "현장 사진을 접수 화면에 연결", 510, 85, "야간 사진 판독 곤란", "흐린 사진은 별도 확인"),
    Case("너울시", "여권 수령 예약", "혼잡 시간대 방문을 분산", 840, 140, "예약 후 미방문", "빈 시간 현장 대기자 배정"),
    Case("해솔군", "귀농 상담 창구 통합", "주거와 영농 문의를 함께 접수", 92, 46, "부서별 답변 시차", "회신 기한 공동 관리"),
    Case("온빛구", "다국어 출생 신고", "번역 서식으로 재작성 감소", 96, 48, "희소 언어 통역 부족", "전화 통역 예약 연계"),
    Case("새봄시", "상수도 요금 감면", "자격 자료를 연계해 증빙 생략", 680, 170, "자격 변경 반영 지연", "변동 자료 매일 확인"),
    Case("들꽃군", "농기계 대여 예약", "재고 확인과 예약 절차 통합", 244, 61, "반납 지연 시 중복 예약", "정비 완료 후 예약 허용"),
    Case("푸른별구", "생활 소음 신고", "신고 위치를 지도에서 지정", 360, 120, "인접 구역 이송 지연", "경계 지역 공동 배정"),
    Case("달샘시", "사업장 폐업 신고", "세무와 영업 신고 서식 통합", 258, 129, "업종별 서식 차이", "업종별 추가 서류 안내"),
    Case("모래빛군", "어업 허가 갱신", "만료 전 대상자에게 문자 안내", 155, 31, "연락처 변경으로 반송", "어촌계 창구 안내 병행"),
    Case("잔별구", "장애인 주차 표지", "차량 등록 자료로 중복 입력 해소", 240, 60, "공동 명의 확인 누락", "공동 명의만 수기 검토"),
    Case("아침결시", "건설 민원 현장 확인", "같은 구간의 점검 일정을 통합", 112, 224, "기상 악화로 일정 변경", "일정 변경 즉시 문자 발송"),
    Case("고운솔군", "고령자 연금 신청", "큰 글씨 서식과 읽어 주기 제공", 130, 26, "방문이 어려운 가구", "찾아가는 신청일 운영"),
    Case("한울구", "보육료 전환 신청", "입소일에 맞춰 신청 시기 안내", 492, 82, "입소일 변경 시 혼선", "변경 알림과 신청 화면 연결"),
    Case("하늬시", "택시 분실물 상담", "운행사와 분실물 접수번호 공유", 414, 138, "현금 승객 차량 확인 곤란", "승차 위치로 후보 차량 검색"),
    Case("햇살군", "산림 작업 신고", "필지별 허용 구역을 지도에 표시", 72, 54, "경계 지점 오차", "현장 확인 대상 구분"),
    Case("바른길구", "무인 발급기 장애 신고", "기기 번호로 위치 자동 전송", 154, 77, "주말 수리 인력 부족", "인근 정상 기기 함께 안내"),
    Case("미리내시", "보건증 발급 안내", "검사 완료 시 온라인 발급 안내", 930, 155, "인증 수단 없는 신청자", "창구 수령 안내 병행"),
    Case("초록숲군", "농업 재해 접수", "현장 사진과 필지 정보를 함께 수집", 182, 182, "통신 음영 지역 전송 실패", "임시 저장 후 재전송"),
    Case("도담구", "전세 계약 신고", "서명 누락을 접수 전에 표시", 584, 146, "공동 계약자 서명 지연", "미서명자에게 재안내"),
    Case("빛고을시", "대형 폐기물 수거", "품목 사진으로 신고 오류 감소", 876, 219, "복합 품목 분류 혼선", "등록 사례 사진 보강"),
    Case("맑은물군", "지하수 관정 신고", "시설 이력으로 기존 자료 재사용", 56, 42, "오래된 기록의 위치 불명", "현장 조사표에 좌표 추가"),
    Case("오름구", "도로 파손 신고", "같은 지점의 중복 신고 묶음 처리", 468, 156, "인접 파손까지 묶이는 오류", "현장 사진으로 분리 확인"),
    Case("꽃마루시", "행사장 사용 허가", "대관 가능일과 심사 일정을 공개", 172, 43, "취소 정보 반영 지연", "취소 즉시 대기자에게 안내"),
    Case("여울군", "섬 지역 증명서 발급", "선착장 이동 창구에서 신청 접수", 48, 0, "이동 준비로 업무 시간 절감 없음", "방문 부담과 업무 시간을 분리 측정"),
    Case("다정구", "돌봄 신청 상담", "상담 기록을 공유해 반복 설명 감소", 228, 114, "기록 열람 권한 차이", "공유 항목과 권한 정비"),
    Case("나래시", "이륜차 등록", "차량 번호로 보험 가입 여부 조회", 324, 81, "신규 계약 반영 지연", "당일 가입 증빙 별도 접수"),
    Case("한들군", "빈집 정비 신청", "소유 관계를 접수 전에 확인", 42, 63, "공동 소유자 동의 지연", "동의 절차를 우편으로 안내"),
    Case("이슬구", "아동 급식 카드", "분실 신고와 재발급 신청 일원화", 126, 42, "배송 기간 급식 공백", "임시 이용권 안내 병행"),
    Case("구름재시", "교통 약자 이동 지원", "자주 쓰는 승차 지점 저장", 648, 108, "장소 변경 신청 누락", "배차 전 위치 재확인"),
    Case("마루빛군", "축사 변경 신고", "인허가와 환경 부서가 함께 검토", 68, 136, "부서별 검토 기준 차이", "공통 점검표 적용"),
    Case("누리숲구", "옥외 광고물 신고", "규격 예시로 보완 요청 감소", 210, 70, "돌출 간판 측정 혼선", "측정 위치 그림 추가"),
    Case("노을시", "체육 시설 이용 감면", "등록 정보로 감면 자격 즉시 확인", 756, 126, "자료 제공 미동의 사례", "증빙 제출 경로 유지"),
    Case("바다솔군", "낚시어선 신고", "검사 일정과 신고 만료일 통합 안내", 84, 28, "조업 중 연락 어려움", "출항 전 안내 시각 선택"),
    Case("솔빛구", "음식점 위생 신고", "누락 서류를 업종별로 미리 표시", 286, 143, "업종 변경 시 안내 오류", "변경 이력 재확인"),
    Case("별하늘시", "공동 주택 하자 상담", "단지별 공통 문의를 모아 회신", 384, 192, "개별 세대 사정 누락", "추가 상담 창구 분리"),
    Case("참샘군", "이동 세무 상담", "마을회관에서 지방세 증빙 접수", 65, 13, "예약 없이 방문해 대기", "현장 접수 시간대 구분"),
    Case("다솜구", "청각 장애인 상담", "문자 상담으로 방문 전 준비 지원", 74, 37, "수어 상담 연결 지연", "영상 상담 시간 예약"),
    Case("강빛시", "버스 불편 신고", "승차 시각과 노선으로 차량 특정", 558, 186, "우회 구간 노선 표시 오류", "임시 운행 기록 연계"),
    Case("아람들군", "임산물 채취 허가", "채취 구역을 지도로 사전 확인", 58, 29, "구역 도면 갱신 지연", "변경 구역 현장 대조"),
    Case("봄내음구", "전통시장 점포 신고", "임대 확인 서류를 한 번만 접수", 144, 72, "계약 만료일 입력 오류", "계약서와 만료일 대조"),
    Case("은하수시", "긴급 복지 상담", "위기 징후에 따라 접수 즉시 배정", 106, 159, "야간 인계 기록 누락", "다음 근무자 확인란 신설"),
    Case("자작숲군", "산촌 난방 지원", "신청 명단과 배송 이력 연계", 205, 41, "도로 통제 시 배송 지연", "마을별 대체 수령지 지정"),
)
_CORRECTION = Case(
    "가람시", "전입 신고 진행 알림", "문자 중복 발송을 제외하고 신고별 재집계", 360, 72,
    "발송 횟수와 처리 건수 혼동", "신고번호별 한 건만 집계",
)
AGENCIES = tuple((row.name, f"office{i}@example.org") for i, row in enumerate(_CASES, 1))


def cases(corrected=False):
    return [_CORRECTION if corrected and i == 0 else row for i, row in enumerate(_CASES)]


_GENERATE = """
import {readFileSync,writeFileSync} from "node:fs";
import {initSync,HwpDocument} from "./engine.mjs";
initSync({module:readFileSync("engine.wasm")});
const {title,labels,records} = JSON.parse(readFileSync(0,"utf8"));
for (const [id,values] of Object.entries(records)) {
    const doc=HwpDocument.createEmpty();
    doc.createBlankDocument();
    doc.insertText(0,0,0,title);
    for (let i=3; i<labels.length; i++) {
        const p=doc.getParagraphCount(0)-1;
        doc.splitParagraph(0,p,doc.getParagraphLength(0,p));
        doc.insertText(0,p+1,0,labels[i]+": "+(values[i]??""));
    }
    const p=doc.getParagraphCount(0);
    doc.splitParagraph(0,p-1,doc.getParagraphLength(0,p-1));
    doc.createTable(0,p,0,3,2);
    for (const [index,label] of labels.slice(0,3).entries()) {
        doc.insertTextInCell(0,p,0,2*index,0,0,label);
        if (values.length) doc.insertTextInCell(0,p,0,2*index+1,0,0,values[index]);
    }
    if (doc.pageCount()!==1) throw Error("fixture_pages");
    writeFileSync(id+".hwpx",doc.exportHwpx());
    doc.free();
}
"""


def samples(assets):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js required for synthetic Onedit exports")
    rows: dict[str, tuple[str, ...]] = {str(i): row.cells() for i, row in enumerate(_CASES)}
    rows.update(request=(), corrected=_CORRECTION.cells())
    with TemporaryDirectory(prefix="galpi-collection-samples-") as temp:
        root = Path(temp)
        weekly._engine(assets, root)
        subprocess.run(
            [node, "--input-type=module", "-e", _GENERATE],
            input=json.dumps(dict(title=TITLE, labels=_LABELS, records=rows)).encode(),
            cwd=root, env={"LANG": "C.UTF-8"}, check=True, timeout=60,
        )
        return {key: (root / f"{key}.hwpx").read_bytes() for key in rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    out = parser.parse_args().directory
    _, verified = Config("https://galpi.test", "https://editor.test").assets()
    docs = samples(verified)
    out.mkdir(parents=True, exist_ok=False)
    for key, raw in docs.items():
        (out / f"{key}.hwpx").write_bytes(raw)
