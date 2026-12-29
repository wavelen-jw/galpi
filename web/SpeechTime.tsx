import type {Turn} from "./chatTypes";
import {Icon} from "./ui";

function duration(seconds:number) {
  const minutes = Math.floor(seconds/60), rest = seconds%60;
  return [minutes && minutes+"분", rest && rest+"초"].filter(Boolean).join(" ");
}

export function SpeechTime({turn}:{turn:Turn}) {
  if (turn.status!=="completed") return null;
  const skill = turn.receipts?.find(r=>r.writingSkill?.speechTime)?.writingSkill;
  if (!skill?.speechTime) return null;
  const {normal,slow} = skill.speechTime, target = skill.speechTarget;
  const over = target && normal > target;
  return <div className="speech-time" role="note" aria-label="예상 낭독 시간">
    <strong><Icon name="clock" size={15}/>예상 낭독 {duration(normal)}</strong>
    <span>천천히 {duration(slow)}</span>
    {target && <span className={over?"speech-over":undefined}>
      배정 {duration(target)}{over ? " · 약 "+duration(normal-target)+" 초과" : slow>target ? " · 천천히 읽으면 초과" : ""}
    </span>}
  </div>;
}
