"""Read the editor's physical grid and bind proposed writes to one live scan.

No HWP parser, target inference, document storage or write-capable model tools.
"""
from dataclasses import dataclass, field
from fastapi import HTTPException
import json
import re

from galpi.backend.store import digest, dump
from .policy import FORM_SCOPE, binding, check, exact, ident, ms, record, sha

WINDOW, MAX_VALUES, MAX_BYTES = 8, 128, 2 * 1024 * 1024
MAX_EDITS, MAX_VALUE, MAX_TOTAL = 16, 4000, 16000
KEYS = ('documentId','documentInstanceId','workingCopyId','mutationRevision','hostVersion')
EDIT_KEYS = ('targetId','op','sourceSha256','formatDigest')
VALUE = 'text empty sourceSha256 format editable reason targetId page'
CELL = 'row column rowSpan columnSpan paragraphCount'
AT = 'kind section block'


def ordered_hash(value):
    # SDK wire 2 canonical form hashes keep array order and sort nested box keys.
    return digest(json.dumps(value,ensure_ascii=False,separators=(',',':'),sort_keys=True).encode())


def require(ok):
    check(ok, 'form_scan_invalid', 409)


def number(n, first=1):
    require(type(n) is int and first <= n < 2**53)
    return n


def check_tables(tables, targets, before, after):
    """The editor attests the layout. Bind one box pair per edited cell, in wire order."""
    require(type(tables) is list and len(tables)==len(targets))
    seen=set()
    for raw in tables:
        row = exact(raw,'targetId before after cell')
        key=ident(row['targetId'])
        require(key in targets and key not in seen)
        seen.add(key)
        exact(row['cell'],'before after')
        for phase,pages in (('before',before),('after',after)):
            for box in (row[phase],row['cell'][phase]):
                exact(box,'page lastPage x y width height')
                require(number(box['page'])<=number(box['lastPage'])<=pages)
                for k in ('x','y','width','height'):
                    number(box[k],1-2**53 if k in ('x','y') else 0)


def small(value):
    return type(value) is str and 0 < len(value) <= 128


def valid_text(text):
    return (type(text) is str and 0 < len(text) <= MAX_VALUE
            and any(ch.isprintable() and not ch.isspace() for ch in text)
            and not re.search(r'[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufffc]', text))


def validate_grid(table):
    """Bounding rectangles, no overlaps and exact area prove coverage even with spans."""
    rows, cols = table['rows'], table['columns']
    boxes, area = [], 0
    for v in table['cells']:
        r,c,h,w = (number(v[k]) for k in CELL.split()[:4])
        require(r+h-1 <= rows and c+w-1 <= cols)
        require(not boxes or (r,c) > boxes[-1][:2])
        require(all(r >= b or c >= d or c+w <= a for _,a,b,d in boxes))
        area += h*w
        boxes.append((r,c,r+h,c+w))
    require(area == rows*cols)


@dataclass
class Scan:
    bound: dict
    scope: list
    expires: int = field(default_factory=lambda: ms()+300_000)
    scan_id: str = ''
    cursor: str | None = None
    cursors: set = field(default_factory=set)
    pending: dict | None = None
    counts: list | None = None
    size: int = 0
    units: int = 0
    blocks: list = field(default_factory=list)
    targets: dict = field(default_factory=dict)
    complete: bool = False
    turn: str | None = None
    draft: dict | None = None
    expected: list | None = None
    preview_allowed: bool = False
    layout_review: bool = False
    ranges: 'TableRanges | None' = None

    def live(self, s):
        check(s.form is self and s.active and self.bound==s.current and self.expires>ms()
              and FORM_SCOPE in s.permissions, 'form_stale',409)
        if self.ranges:
            check(s.cell_ranges and ms()<self.ranges.deadline, 'form_stale',409)

    def require_turn(self, db, s):
        self.live(s)
        row=db.execute("""SELECT t.answer,t.status FROM active_chats c JOIN turns t ON t.id=c.head
                          WHERE c.id=? AND c.owner=? AND t.owner=? AND t.id=?
                          AND NOT EXISTS(SELECT 1 FROM withheld w WHERE w.turn=t.id AND w.owner=t.owner)""",
                       (s.chat,s.owner,s.owner,self.turn)).fetchone()
        check(self.draft and row and row['status']=='completed' and row['answer']==self.draft['summary']
              and (not s.source or record(db,s.owner,s.source)['approved']!=0), 'form_stale',409)

    def authorized(self, db, s, method, query):
        self.live(s)
        if method=='listTargets':
            require(not self.complete and not self.pending)
            self.pending=query
        else:
            self.require_turn(db,s)
            check(method=='previewFormEdits' and self.expected and not self.preview_allowed)
            self.preview_allowed=True

    def append(self, s, page, db=None):
        self.live(s)
        query,self.pending=self.pending,None
        if not query:
            raise HTTPException(409, 'form_scan_invalid')
        require(binding(page['binding'])==s.current)
        exact(page,'binding scanId expiresAt blocks nextCursor sectionCount blockCounts')
        self.size+=len(dump(page).encode())
        check(self.size<MAX_BYTES,'form_too_large',413)
        if not self.scan_id:
            self.scan_id=ident(page['scanId'])
            self.expires=number(page['expiresAt'])
            require(ms()<self.expires<=ms()+305_000)
            counts = page['blockCounts']
            if type(counts) is not list or len(counts)!=len(self.scope):
                raise HTTPException(409,'form_scan_invalid')
            self.counts=counts
            for item, grant in zip(self.counts,self.scope):
                exact(item,'section count')
                require(number(item['section'])==grant['section'])
                number(item['count'],0)
        if self.counts is None:
            raise HTTPException(409, 'form_scan_invalid')
        require(page['scanId']==self.scan_id and page['expiresAt']==self.expires
                and page['blockCounts']==self.counts and number(page['sectionCount'])==len(self.counts))
        require(type(page['blocks']) is list)
        used=0
        for block in page['blocks']:
            if self.ranges:
                require(len(page['blocks'])==1)
                used=self.ranges.ingest(self,block)
                require(used<=query['count'])
                continue
            pos=number(block['section']),number(block['block'])
            prev=self.blocks[-1] if self.blocks else None
            continuing=prev and prev.get('fragment') in ('first','middle')
            if prev:
                last=(prev['section'],prev['block'])
                require(pos==last if continuing else pos>last)
            if block['kind']=='table':
                exact(block, AT+' tableId rows columns page fragment cells')
                ident(block['tableId'])
                number(block['rows'])
                number(block['columns'])
                require(type(block['cells']) is list and 1<=len(block['cells'])<=WINDOW)
                if continuing and prev is not None:
                    require(block['fragment'] in ('middle','last') and
                            all(prev[k]==block[k] for k in ('tableId','rows','columns')))
                    prev['cells'].extend(block['cells'])
                    prev['fragment']=block['fragment']
                else:
                    require(block['fragment'] in ('first','whole') and
                            not any(b.get('tableId')==block['tableId'] for b in self.blocks))
                    self.blocks.append(block)
                used+=len(block['cells'])
                if block['fragment'] in ('whole','last'):
                    validate_grid(self.blocks[-1])
            else:
                require(not continuing and block['kind'] in ('paragraph','unsupported'))
                if block['kind']=='unsupported':
                    exact(block,AT+' reason')
                    require(small(block['reason']))
                self.blocks.append(block)
                used+=1
            require(used<=query['count'])
        self.units+=used
        check(self.units<=MAX_VALUES,'form_too_large',413)
        self.cursor=page['nextCursor']
        if self.cursor is not None:
            require(used and ident(self.cursor) not in self.cursors)
            self.cursors.add(self.cursor)
        else:
            if self.ranges:
                require(used>0)
                return self.ranges.finish(self,s,db)
            self.finish_scan()
        return {'complete':self.complete}

    def finish_scan(self):
        if self.counts is None:
            raise HTTPException(409, "form_scan_invalid")
        require(not self.blocks or self.blocks[-1].get('fragment') not in ('first','middle'))
        wanted=[]
        for grant,count in zip(self.scope,self.counts):
            end=min(count['count'],grant['lastBlock'])
            require(end-grant['firstBlock']<MAX_VALUES)
            wanted.extend((grant['section'],i) for i in range(grant['firstBlock'],end+1))
        require([(b['section'],b['block']) for b in self.blocks]==wanted)
        ids=set()
        for block in self.blocks:
            if block['kind']=='unsupported':
                continue
            cell=block['kind']=='table'
            for v in (block['cells'] if cell else [block]):
                exact(v,(CELL if cell else AT)+' '+VALUE)
                text=v['text']
                require(type(v['editable']) is bool)
                if cell:
                    number(v['paragraphCount'],0)
                if v['reason']=='PROTECTED':
                    require(text is None)
                if v['page'] is not None:
                    number(v['page'])
                if text is None:
                    require(v['empty'] is None and v['sourceSha256'] is None and v['format'] is None)
                else:
                    require(type(text) is str and v['empty'] is (text=='')
                            and digest(text.encode())==sha(v['sourceSha256']))
                if v['editable']:
                    require(text is not None and (cell or text!='') and v['reason'] is None)
                    require(not cell or v['paragraphCount']==1)
                    require(ident(v['targetId']) not in ids)
                    ids.add(v['targetId'])
                    sha(v['format']['formatDigest'])
                else:
                    require(v['targetId'] is None and small(v['reason']))
                ref=f'F{len(self.targets)+1}'
                self.targets[ref]=(block,v)
        self.complete=True

    def model_data(self):
        # Only references local to this turn. Never include handles, versions, hashes or proofs.
        tables={}
        data=[]
        for ref,(b,v) in self.targets.items():
            row=dict(ref=ref,text=v['text'],editable=v['editable'])
            if not v['editable']:
                row['reason']=v['reason']
            if b['kind']=='table':
                row.update({k:v[k] for k in CELL.split()})
                key=(b['section'],b['block'])
                if key not in tables:
                    tables[key]=dict(kind='table',section=key[0],block=key[1],
                                     rows=b['rows'],columns=b['columns'],cells=[])
                    data.append(tables[key])
                tables[key]['cells'].append(row)
            else:
                data.append(dict(row,kind='paragraph',section=b['section'],block=b['block']))
        for b in self.blocks:
            if b['kind']=='unsupported':
                data.append({k:b[k] for k in ('section','block','kind','reason')})
        if self.counts is None:
            raise HTTPException(409, "form_scan_invalid")
        actual=[dict(r,lastBlock=min(r['lastBlock'],size['count'])) for r,size in zip(self.scope,self.counts)]
        return dict(scope=actual,blocks=sorted(data,key=lambda b:(b['section'],b['block'])))

    def describe(self, ref):
        b,v=self.targets[ref]
        place=f"{b['section']}구역 · 블록 {b['block']} · "
        if b['kind']=='paragraph':
            return place+'문단'
        place+=f"표 · {v['row']}행 {v['column']}열"
        if v['rowSpan']>1 or v['columnSpan']>1:
            place+=f" ({v['rowSpan']}×{v['columnSpan']} 병합)"
        return place

    def choices(self):
        """The user may correct an assignment within this scan. No new or held values."""
        if self.draft is None:
            raise HTTPException(409, 'form_stale')
        held={i['ref'] for i in self.draft['holds']}
        return [dict(ref=k,place=self.describe(k),before=v['text'])
                for k,(_,v) in self.targets.items() if v['editable'] and k not in held]

    def reject_preview(self, db, s, data):
        """Drop only a failed, unapproved attempt. Retry still goes through issue and review."""
        exact(data,'sessionId binding scanId turn keepDraft')
        self.require_turn(db,s)
        require(data['keepDraft'] is True and data['turn']==self.turn and self.complete
                and self.expected and not s.review and not s.permit)
        if s.targeting:
            require(s.targeting.get('form')==self.scan_id and s.targeting['method']=='previewFormEdits')
            s.targeting=None
        self.preview_allowed=False
        self.expected=None

    def issue(self, db, s, data, *, refreshed=False):
        """Select a subset of the displayed draft or explicit user corrections, never new IDs."""
        self.require_turn(db,s)
        require(self.complete and not self.pending)
        self.layout_review='layoutReview' in data
        exact(data,'sessionId binding turn values'+(' layoutReview' if self.layout_review else ''))
        if self.layout_review:
            require(s.layout_review and data['layoutReview'] is True)
        require(data['turn']==self.turn)
        values=data['values']
        s.review=s.permit=s.targeting=None
        self.expected=None
        self.preview_allowed=False
        if self.draft is None:
            raise HTTPException(409, 'form_stale')
        original={i['ref']:i['value'] for i in self.draft['items']}
        if values is None:
            values=[{'ref':k,'value':v} for k,v in original.items()]
        if not values:
            check(values==[] and not original,'form_no_changes',422)
            return dict(self.draft,request=None,choices=[],scanId=self.scan_id)
        check(type(values) is list and len(values)<=MAX_EDITS,'form_batch_limit',422)
        edits={}
        origins=set()
        choices=self.choices()
        eligible={o['ref'] for o in choices}
        for pair in values:
            exact(pair,'ref value to' if 'to' in pair else 'ref value')
            origin,value=pair['ref'],pair['value']
            ref=pair.get('to',origin)
            check(origin in original and origin not in origins and ref in eligible and ref not in edits
                  and valid_text(value),'form_value',422)
            origins.add(origin)
            _,v=self.targets[ref]
            check(v['editable'] and v['text']!=value,'form_value',422)
            edits[ref]=dict(targetId=v['targetId'],op='fillEmptyCell' if v['empty'] else 'replaceText',
                            sourceSha256=v['sourceSha256'],formatDigest=v['format']['formatDigest'],
                            replacement=value)
        check(sum(len(e['replacement']) for e in edits.values())<=MAX_TOTAL,'form_batch_limit',422)
        if self.ranges and not refreshed:
            return self.ranges.refresh(self,s,data,edits)
        require(all(e['targetId'] for e in edits.values()))
        self.expected=[dict(targetId=e['targetId'],op=e['op'],sourceSha256=e['sourceSha256'],
                            formatDigest=e['formatDigest'],before=v['text'],after=e['replacement'])
                       for ref,(_,v) in self.targets.items() if (e:=edits.get(ref))]
        query=dict(scanId=self.scan_id, editsDigest=ordered_hash(
            [[e[k] for k in (*EDIT_KEYS,'replacement')] for e in edits.values()]))
        s.targeting=dict(method='previewFormEdits',query=query,binding=self.bound,form=self.scan_id,
                         until=min(self.expires,ms()+15000))
        # The proposal is checked in document order even if the user moved items.
        request: dict = dict(scanId=self.scan_id,edits=list(edits.values()))
        if self.layout_review:
            request.update(layoutReview=True)
        return dict(self.draft,choices=choices,request=request)

    def review(self, db, s, p):
        self.require_turn(db,s)
        if not self.preview_allowed or not self.expected:
            raise HTTPException(409, 'form_preview_missing')
        self.preview_allowed=False
        exact(p,'proposalId previewDigest binding scanId expiresAt changes layout')
        require(binding(p['binding'])==self.bound and p['scanId']==self.scan_id)
        require(p['expiresAt']<=min(self.expires,ms()+185_000))
        check(p['changes']==self.expected,'editor_preview_mismatch',409)
        layout=exact(p['layout'],'beforePages afterPages status warnings'+(' tables' if self.layout_review else ''))
        warnings=layout['warnings']
        require(layout['status'] in ('checked','warning') and type(warnings) is list
                and all(type(v) is str for v in warnings))
        layout_vector=[number(layout['beforePages']),number(layout['afterPages']),layout['status'],warnings]
        if self.layout_review:
            cells={v['targetId'] for b,v in self.targets.values() if b['kind']=='table'}
            check_tables(layout['tables'],cells.intersection(c['targetId'] for c in self.expected),
                         layout['beforePages'],layout['afterPages'])
            layout_vector.append(layout['tables'])
        subject=ident(p['proposalId'])
        expected=ordered_hash([FORM_SCOPE,s.sid,subject,self.scan_id,[self.bound[k] for k in KEYS],
             [[c[k] for k in (*EDIT_KEYS,'before','after')] for c in self.expected],layout_vector,p['expiresAt']])
        check(expected==p['previewDigest'],'editor_preview_mismatch',409)
        return subject


def allow_scan(s,d):
    query=d['query']
    check(FORM_SCOPE in s.permissions and s.active and not s.receipt and d.get('method')=='listTargets')
    require(number(query['count'])<=WINDOW)
    if 'scope' in query:
        exact(d,'sessionId binding method query grant')
        check(d['grant'] is True)
        exact(query,'kind scope count')
        cells='cellRanges' in query['scope']
        ranges=exact(query['scope'],'sections cellRanges' if cells else 'sections')['sections']
        if type(ranges) is not list or not 1<=len(ranges)<=MAX_VALUES:
            raise HTTPException(409, 'form_scan_invalid')
        last=0
        for r in ranges:
            r=exact(r,'section firstBlock lastBlock')
            require(number(r['section'])>last and number(r['firstBlock'])<=number(r['lastBlock']))
            last=r['section']
        if cells:
            require(s.cell_ranges and len(ranges)==1 and ranges[0]['firstBlock']==ranges[0]['lastBlock'])
            # Only the first full window is client-originated. No arbitrary partial grants.
            require(dump(query['scope']['cellRanges'])==dump([dict(first=1,last=MAX_VALUES)]))
        s.clear_form()
        # A form scan cannot be used as a single-selection lookup or grant.
        s.edit=None
        s.observed.difference_update(('listTargets','pinTarget','previewEdits'))
        s.form=Scan(s.current,ranges)
        if cells:
            s.form.ranges=TableRanges(s.form.expires)
    else:
        exact(d,'sessionId binding method query')
        exact(query,'kind scanId cursor count')
        require(s.form and not s.form.complete and not s.form.pending and s.form.scan_id==query['scanId']
                and s.form.cursor and s.form.cursor==query['cursor'])
        s.form.live(s)
    s.targeting=dict(binding=s.current,method='listTargets',query=query,form=True,until=ms()+15000)
    return {'ok':True}


@dataclass
class TableRanges:
    """One bounded table in a Scan. The editor invalidates old targets at every new query."""
    deadline: int
    pending: list = field(default_factory=lambda: list(range(1,MAX_VALUES+1)))
    identity: tuple | None = None
    used_scans: set = field(default_factory=set)
    planned: dict | None = None
    handles: dict = field(default_factory=dict)

    def ingest(self, scan, b):
        exact(b, AT+' tableId rows columns page fragment cellCount cells')
        grant=scan.scope[0]
        require(b['kind']=='table' and number(b['section'])==grant['section']
                and number(b['block'])==grant['firstBlock']<=scan.counts[0]['count'])
        total=number(b['cellCount'])
        require(total<=1_000_000 and type(b['cells']) is list and 1<=len(b['cells'])<=WINDOW)
        key=(sha(b['tableId']),number(b['rows']),number(b['columns']),total,scan.counts[0]['count'])
        if self.identity is None:
            self.identity=key
            scan.blocks=[dict(b,cells=[],fragment='whole')]
            self.pending=self.pending[:total]
        require(self.identity==key)
        table: dict = scan.blocks[0]
        cells=b['cells']
        first=number(cells[0]['cellIndex'])==1
        last=number(cells[-1]['cellIndex'])==total
        require(b['fragment']==(('whole' if first else 'last') if last else ('first' if first else 'middle')))
        for raw in cells:
            raw=exact(raw, CELL+' '+VALUE+' cellId cellIndex')
            ix=number(raw['cellIndex'])
            require(self.pending and ix==self.pending.pop(0) and
                    sha(raw['cellId'])==ordered_hash([key[0],ix-1]))
            cell={k:v for k,v in raw.items() if k not in ('cellIndex','cellId')}
            if self.planned is None:
                require(ix==1+len(table['cells']))
                table['cells'].append(cell)
            else:
                baseline=table['cells'][ix-1]
                fresh=ident(cell['targetId'])
                require(fresh not in self.handles.values() and baseline['editable'])
                # Recheck cell address, original text, digest, formatting, paragraph count and eligibility.
                require(dump(dict(cell,targetId=None))==dump(dict(baseline,targetId=None)))
                self.handles[ix]=fresh
        return len(cells)

    def start(self, scan, s, indices):
        require(scan.scan_id and indices and len(indices)<=MAX_VALUES and not scan.pending)
        self.used_scans.add(scan.scan_id)
        scan.scan_id=''
        scan.complete=False
        scan.units=0
        scan.cursors.clear()
        self.pending=indices
        ranges=[]
        for ix in indices:
            if ranges and ix==ranges[-1]['last']+1:
                ranges[-1]['last']=ix
            else:
                ranges.append(dict(first=ix,last=ix))
        require(len(ranges)<=MAX_EDITS)
        query=dict(kind='form',scope=dict(sections=scan.scope,cellRanges=ranges),count=WINDOW)
        s.targeting=dict(binding=scan.bound,method='listTargets',query=query,form=True,until=min(ms()+15000,self.deadline))
        return dict(nextQuery=query)

    def refresh(self,scan,s,data,edits):
        require(not self.planned)
        self.planned=data
        self.handles.clear()
        for _,v in scan.targets.values():
            v['targetId']=None
        return self.start(scan,s,sorted(int(ref[1:]) for ref in edits))

    def finish(self,scan,s,db):
        require(not self.pending and scan.scan_id not in self.used_scans)
        table: dict = scan.blocks[0]
        if self.planned is None:
            start=len(table['cells'])+1
            if start<=table['cellCount']:
                return self.start(scan,s,list(range(start,min(table['cellCount']+1,start+MAX_VALUES))))
            validate_grid(table)
            scan.finish_scan()
            for _,v in scan.targets.values():
                v['targetId']=None
            return dict(complete=True)
        for ix,target in self.handles.items():
            table['cells'][ix-1]['targetId']=target
        scan.complete=True
        data,self.planned=self.planned,None
        return dict(complete=True,plan=scan.issue(db,s,data,refreshed=True))
