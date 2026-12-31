"""Regenerate the two fictional, local-only introductory forms from a blank page."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
from lxml import etree
from galpi.onedit import reading, body_tables


def example(name, lines, rows):
    with ZipFile(BytesIO(reading.render("\n".join(lines)))) as src:
        section = etree.fromstring(src.read("Contents/section0.xml"))
        header = etree.fromstring(src.read("Contents/header.xml"))
        tables = body_tables.BodyTables(header, section)
        tables.insert(section.findall("{*}p")[1], rows, ["CENTER","LEFT"])
        with ZipFile(Path(__file__).with_name(name+".hwpx"),"w") as out:
            for item in src.infolist():
                data = src.read(item)
                if item.filename == "Contents/section0.xml":
                    data = etree.tostring(section,encoding="utf-8",xml_declaration=True)
                elif item.filename == "Contents/header.xml":
                    data = etree.tostring(header,encoding="utf-8",xml_declaration=True)
                out.writestr(item,data)


if __name__ == "__main__":
    example("press", ["보도자료","보도시점","주민과 함께 만드는 열린 도서관",
        "가람시는 지역 주민이 가까운 도서관에서 다양한 교육 프로그램에 참여할 수 있도록 시민 강좌를 운영합니다."],
        [["보도시점","2026년 9월 2일 오전 9시"],["배포","2026년 9월 1일"]])
    example("plan", ["사업 추진 계획","사업 개요","세부 추진 내용",
        "주민 의견을 수렴하여 사업의 세부 내용을 확정하고 참여 기관과 담당 업무를 협의합니다."],
        [["사업명","도서관 시민 강좌"],["주관부처","문화교육과"],["협조기관","가람도서관"],["기간","9월부터 11월까지"],["소요예산","500만 원"]])
