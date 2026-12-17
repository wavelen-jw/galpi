import { type FormEvent } from "react";
import { Brand, Icon } from "./ui";
import { hosted } from "./site";
import { SERVICE_NAME } from "./serviceName";

type EntryProps = {
  archive: boolean;
  pending: boolean;
  error: string;
  submit: (code: string) => void;
  guest: () => void;
  readerOnly?: boolean;
};

// Only the original code is submitted. Credentials stay out of browser storage.
export function Entry({ archive, pending, error, submit, guest, readerOnly }: EntryProps) {
  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = event.currentTarget.elements.namedItem("access") as HTMLInputElement;
    const code = input.value.trim();
    if (!code || pending) return;
    input.value = "";
    submit(code);
  }
  const archiveOnly = archive && !hosted;
  const reading = archiveOnly || readerOnly;
  return (
    <main className="entry">
      <div className="entry-art" aria-hidden="true" />
      <div className="wordmark"><Brand size={33}/>{SERVICE_NAME}</div>
      <div className="entry-body">
        <div className="entry-content">
          <h1>{readerOnly ? "평가 자료 열람" : "대화 시작하기"}</h1>
          <p>{reading ? "열람 코드로 보관된 대화와 모델별 답변을 확인하세요." : hosted ? "기존 접속 코드로 대화와 한글 문서 편집을 시작하세요." : "접속 코드를 입력해 내 대화와 자료를 불러오세요."}</p>
          <form onSubmit={connect} autoComplete="off">
            <label htmlFor="entry-code">{reading ? "열람 코드" : "접속 코드"}</label>
            <div className="entry-field">
              <Icon name="lock" size={18} />
              <input id="entry-code" type="password" name="access" required autoComplete="off"
                autoFocus={!window.matchMedia("(pointer: coarse)").matches}
                placeholder={reading ? "열람 코드를 입력하세요" : "접속 코드를 입력하세요"}
                maxLength={archive ? 128 : undefined} readOnly={pending}
                aria-invalid={!!error} aria-describedby={error ? "login-error" : undefined}/>
            </div>
            {error && <div id="login-error" role="alert">{error}</div>}
            <button type="submit" disabled={pending} className="primary full">
              {pending ? "확인 중…" : reading ? "대화 목록 열기" : "계속하기"} <Icon name="arrow" size={18}/>
            </button>
          </form>
          {readerOnly ? <a className="intro-link" href="/">대화로 돌아가기</a> : hosted && <a className="intro-link" href="/about/" target="_blank" rel="noopener noreferrer">
            서비스 소개<Icon name="external" size={15}/>
          </a>}
          {archiveOnly && <>
            <div className="split">또는</div>
            <button className="secondary full" disabled={pending} onClick={guest}>
              <Icon name="chat" size={18}/>코드 없이 체험하기
            </button>
            <small>공개 체험에서는 텍스트로만 대화할 수 있습니다.</small>
          </>}
        </div>
      </div>
    </main>
  );
}
