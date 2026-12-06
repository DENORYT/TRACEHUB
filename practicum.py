"""Synthetic exhibits with known answers; no external services required."""
import hashlib, io, json, re, zipfile
from flask import abort, redirect, render_template, request, send_file, session, url_for

NAMES = ['Receipt and integrity', 'Reconstruct a timeline', 'Review an attribution claim']
LEVEL = ['Beginner','Intermediate','Advanced']

def packet(part, version):
    tag=['Cedar','Willow'][version]; minute=10+version*20
    if part==1:
        original=f'{tag} field note\nReceipt 42: one sealed exhibit.\n'; digest=hashlib.sha256(original.encode()).hexdigest()
        exhibits={'E1-original.txt':original,'E2-working.txt':original if version==0 else original.replace('42','43'),
                  'E3-receipt.csv':'item,from,to,time_utc\n'+f'{tag}-42,Intake,Lee,10:00\n{tag}-42,Rao,Archive,11:00\n'}
        expected=hashlib.sha256(exhibits['E2-working.txt'].encode()).hexdigest()
        fields=[('Working-copy SHA-256',expected,'Hash the downloaded E2 file, including its line endings.'),('Do the two digests agree? Enter yes or no.','yes' if digest==expected else 'no','Compare E1 and E2 as files. Displayed text is not the byte stream.'),('Whose receipt from Lee is missing? Enter the recipient’s surname.','Rao','Trace where possession changes between the two rows of E3.')]
        model='Compare E1 and E2 with SHA-256 and record both values. E3 records Lee receiving the item and Rao releasing it, but no Lee-to-Rao transfer. Byte verification cannot fill that gap.'
        brief='Verify the working copy and decide whether the receipt accounts for every handoff. Download the bundle before hashing the files.'
    elif part==2:
        offset=[80,40][version]; spread=[6,4][version]; gap=[3,12][version]; raw=minute*60+offset
        fmt=lambda sec:f'08:{sec//60:02}:{sec%60:02}'
        exhibits={'E1-workstation.csv':f'id,clock,time,activity\nW17,device,{fmt(raw)},export saved\n','E2-calibration.txt':f'Device clock read {offset} seconds ahead of UTC throughout this interval. Remaining uncertainty: plus or minus {spread} seconds.\n','E3-gateway.csv':f'id,time_utc,activity\nG41,{fmt(minute*60+gap)},request received\nReference clock treated as exact for this exercise.\n'}
        fields=[('Earliest possible export time (HH:MM:SS UTC)',fmt(minute*60-spread),'Subtract the clock offset, then subtract the uncertainty.'),('Latest possible export time (HH:MM:SS UTC)',fmt(minute*60+spread),'Add the uncertainty to the corrected time.'),('Can you establish that the export preceded G41? Enter yes or no.','yes' if gap>spread else 'no','Compare the entire export interval with G41, not just its midpoint.')]
        brief='Determine whether the export must have happened before the gateway request. Show your clock correction and keep the original timestamp in your report.'
        model=f'W17 minus {offset} seconds gives {fmt(minute*60)} UTC. E2 bounds its possible time to {fields[0][1]}–{fields[1][1]}. G41 is '+('outside that interval; the export preceded the request.' if gap>spread else 'inside that interval; the order is unresolved.')+' Timing alone does not link the events causally.'
    else:
        rev=4+version; job=rev if version else rev-1
        exhibits={'E1-audit.csv':f'event,utc,account,object,revision,client_id\nA74,10:01,atlas,{tag}.csv,{rev},'+('svc-sync' if version else 'unrecorded')+'\n','E2-sync.csv':f'job,utc,client_id,object,revision,result\nJ12,10:01,svc-sync,{tag}.csv,{job},success\n','E3-scope.txt':'The account is shared. This export contains file revisions and service jobs for one tenant, 10:00–10:05 UTC. No user-session records were collected.\n'}
        fields=[('Which revision does A74 record?',str(rev),'Check the revision field of the audit row.'),('Does J12 match both the uploaded revision and recorded client ID? Enter yes or no.','yes' if version else 'no','Compare the client and revision columns, not only the minute.'),('Can these records identify a particular human operator? Enter yes or no.','no','Check the account scope and the absence of user-session records.')]
        brief='A reviewer claims that the account owner manually uploaded the file. Report what the audit and job records support, and propose one useful follow-up.'
        model=f'A74 records revision {rev} under atlas. J12 '+('matches the revision and service client, supporting an automated upload.' if version else 'concerns a different revision. It does not explain A74 on its own.')+' E3 describes a shared account. Seek independent session or revision-specific records before naming a person.'
    return brief,exhibits,fields,model

def install(app, db):
    with db() as c:c.execute('CREATE TABLE IF NOT EXISTS practical_reports(u TEXT,part INTEGER,version INTEGER,body TEXT NOT NULL,PRIMARY KEY(u,part,version))')

    @app.route('/practical/<int:part>/<int:version>',methods=['GET','POST'])
    def practical(part,version):
        if not (1<=part<=3 and version in (0,1)):abort(404)
        brief,exhibits,fields,model=packet(part,version);owner=session['id']
        if request.method=='POST':
            values=[request.form.get('v'+str(i),'').strip() for i in range(len(fields))];notes=[request.form.get(k,'').strip() for k in ('finding','method','limit')]
            if any(not x or len(x)>3000 for x in values+notes):abort(400,'Complete each field in 1–3000 characters.')
            with db() as c:c.execute('INSERT OR REPLACE INTO practical_reports VALUES(?,?,?,?)',(owner,part,version,json.dumps([values,notes])))
            return redirect(url_for('practical',part=part,version=version)+'#feedback')
        with db() as c:r=c.execute('SELECT body FROM practical_reports WHERE u=? AND part=? AND version=?',(owner,part,version)).fetchone()
        values,notes=json.loads(r[0]) if r else (['']*len(fields),['']*3)
        results=[v.casefold()==f[1].casefold() for v,f in zip(values,fields)]
        citations=set(re.findall(r'\bE[123]\b',' '.join(notes).upper()))
        return render_template('practical.html',part=part,version=version,title=NAMES[part-1],level=LEVEL[part-1],brief=brief,exhibits=exhibits,fields=fields,model=model,values=values,notes=notes,saved=bool(r),results=results,citations=citations)

    @app.get('/practical/<int:part>/<int:version>/bundle')
    def evidence_bundle(part,version):
        if not (1<=part<=3 and version in (0,1)):abort(404)
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
            for name,text in packet(part,version)[1].items():z.writestr(name,text.encode('utf-8'))
        buf.seek(0);return send_file(buf,mimetype='application/zip',as_attachment=True,download_name=f'training-{part}-{version+1}.zip')
