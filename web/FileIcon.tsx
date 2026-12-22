const office: Record<string, [string, string, string]> = {
  docx: ["W", "#185abd", "#41a5ee"],
  xlsx: ["X", "#107c41", "#33c481"],
  pptx: ["P", "#c43e1c", "#ff9166"],
};

function artwork(ext: string) {
  const app = office[ext];
  if (app) {
    const [letter, dark, light] = app;
    return <>
      <rect x="11" y="3" width="25" height="30" rx="2.5" fill={dark}/>
      <path d="M11 6Q11 3 14 3H33Q36 3 36 6V18H11Z" fill={light}/>
      <path d="M11 11H36V25H11Z" fill="white" opacity=".18"/>
      {letter==="X" ? <path d="M24 3V33M11 11H36M11 18H36M11 25H36" stroke="#064e32" opacity=".42"/> :
        letter==="P" ? <path d="M26 7V14H33A7 7 0 1 1 26 7" fill="#fff4de"/> :
        <path d="M21 12H32M21 17H32M21 22H30" stroke="white" strokeWidth="1.6"/>}
      <rect x="3" y="11" width="20" height="20" rx="2" opacity=".18"/>
      <rect x="1" y="9" width="20" height="20" rx="2" fill={dark}/>
      <text x="11" y="24" fontSize="14" fill="white">{letter}</text>
    </>;
  }
  if (ext==="zip") return <>
    <path fill="#eaa632" d="M1 8Q1 5 4 5H14L18 9H33Q35 9 35 12V29H1Z"/>
    <rect x="2" y="11" width="33" height="18" fill="#fff5cd"/>
    <rect x="1" y="13" width="34" height="18" rx="2" fill="#ffd264"/>
    <path stroke="#79623c" strokeWidth="4" strokeDasharray="1.5 1" d="M24 13V24"/>
    <rect x="21" y="22" width="6" height="6" rx="1" fill="#79623c"/>
  </>;
  const han = ext==="hwp" || ext==="hwpx";
  const table = ext==="csv" || ext==="tsv";
  const pdf = ext==="pdf";
  const photo = ["png","jpg","jpeg","webp"].includes(ext);
  const label = ext==="markdown" ? "MD" : ext.toUpperCase();
  return <>
    <path d="M6 2H23L31 10V34H6Z" fill="white" stroke="#9caec4" strokeLinejoin="round"/>
    <path d="M23 2V10H31" fill="#dce6f1" stroke="#9caec4"/>
    {han ? <g fill="#087acb">
      <path d="M10 10H22V12H10ZM14 7H18V9H14ZM23 13H25V22H23ZM26 13H28V22H26Z"/>
      <ellipse cx="16" cy="17" rx="4.5" ry="3.5" fill="none" stroke="#087acb" strokeWidth="2"/>
    </g> : pdf ? <path d="M10 21C17 18 21 5 17 6S20 21 26 18S12 16 10 21Z" fill="none" stroke="#df2925" strokeWidth="1.7"/> :
      photo ? <><path fill="#68b9ee" d="M9 12H28V28H9Z"/><circle cx="14" cy="16" r="2" fill="#ffec97"/><path fill="#2472be" d="M9 28L15 20L19 24L23 17L28 23V28Z"/></> :
      table ? <path stroke="#138456" fill="none" d="M10 11H27V21H10ZM10 16H27M16 11V21M22 11V21"/> :
      <path stroke="#7c94ad" strokeWidth="1.5" d="M10 12H26M10 16H26M10 20H22"/>}
    {!photo && label && <>
      <rect x="2" y="23" width="29" height="10" rx="1.5" fill={han?"#087acb":pdf?"#d62424":table?"#107c41":"#506786"}/>
      <text x="16.5" y="31" fontSize={label.length>3?8:9} fill="white">{label}</text>
    </>}
  </>;
}

export function FileIcon({name}: {name:string}) {
  const ext = name.match(/\.(markdown|[a-z0-9]{1,5})$/i)?.[1].toLowerCase() ?? "";
  return <span className="file-kind" aria-hidden="true">
    <svg viewBox="0 0 36 36" width="36" height="36" textAnchor="middle" fontFamily="Arial, sans-serif" fontWeight="bold">
      {artwork(ext)}
    </svg>
  </span>;
}
