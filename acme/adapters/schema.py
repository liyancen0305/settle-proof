"""Application schema following workspace identity. Each statement runs inside the migration transaction."""

from acme.domain.records import Intake, Payment, Workflow


def labels(enum):
    return tuple(x.value for x in enum)


VERSION = "foreign key(invoice_id,version) references invoice_version(invoice_id,version)"
SUBJECT = "invoice_id text not null, version integer not null"
EVIDENCE = "references evidence(invoice_id,version,evidence_id)"

APP = f"""
create table actor(actor_id text primary key, role text not null, kind text not null) strict;
create table grant_record(grant_id text not null, revision integer not null check(revision>0),
 actor_id text not null references actor, capability text not null, scope text not null,
 valid_from text not null, valid_until text check(valid_until>valid_from), primary key(grant_id,revision)) strict;
create table revocation(grant_id text not null, revision integer not null, recorded_at text not null,
 reason text not null, primary key(grant_id,revision), foreign key(grant_id,revision) references grant_record) strict;
create table policy_revision(revision text primary key, facts text not null check(json_valid(facts))) strict;
create table obligation_control(canonical_id text primary key, policy text not null references policy_revision,
 pending text not null default '[]' check(json_valid(pending))) strict;
create table document(document_id text primary key,digest text not null unique,storage_key text not null unique,
 media_type text not null,size_bytes integer not null check(size_bytes>=0)) strict;
create table upload_item(item_id text primary key,batch_id text not null,ordinal integer not null,
 name text not null,document_id text references document,outcome text not null check(outcome in {labels(Intake)}),
 reason text,invoice_id text references invoice, unique(batch_id,ordinal)) strict;
create table invoice(invoice_id text primary key,canonical_id text not null references obligation_control,
 current_version integer not null,row_version integer not null check(row_version>=0),
 workflow text not null check(workflow in {labels(Workflow)}),received_at text not null,
 unique(invoice_id,canonical_id),foreign key(invoice_id,current_version) references invoice_version
 deferrable initially deferred) strict;
create table invoice_version({SUBJECT} check(version>0),document_id text not null references document,
 state text not null default 'DRAFT' check(state in ('DRAFT','SEALED')),
 supplier_id text,supplier text,invoice_number text,amount_minor integer,currency text check(currency='USD'),
 issue_date text,due_date text,created_by text not null references actor,reason text not null,
 prior_version integer, primary key(invoice_id,version),foreign key(invoice_id) references invoice,
 check((version=1 and prior_version is null) or (version>1 and prior_version is version-1)),
 foreign key(invoice_id,prior_version) references invoice_version) strict;
create index vendor_number on invoice_version(lower(trim(supplier)),lower(trim(invoice_number)));
create table line_item({SUBJECT},ordinal integer not null,item text not null,quantity integer not null,
 unit_price_minor integer,primary key(invoice_id,version,ordinal),{VERSION}) strict;
create table editor_exclusion(canonical_id text not null references obligation_control,
 actor_id text not null references actor,primary key(canonical_id,actor_id)) strict;
create table run(run_id text primary key,{SUBJECT}, owner text not null,generation integer not null check(generation>0),
 checkpoint integer not null default 0 check(checkpoint>=0),unique(invoice_id,version,run_id),{VERSION}) strict;
create table stage_result(run_id text not null references run, checkpoint integer not null,stage text not null,
 pass_number integer not null check(pass_number>0),result text not null check(json_valid(result)),
 primary key(run_id,checkpoint),unique(run_id,stage,pass_number)) strict;
create table evidence(evidence_id text primary key,{SUBJECT},locator text not null check(json_valid(locator)
 and json_extract(locator,'$.kind') is not null and json_extract(locator,'$.kind') in ('TXT','CSV','PDF','JSON')),
 origin text not null check(origin in ('Synthetic','Case Provided','Assumption')),
 method text check(method in ('Measured','Estimated')), snapshot text not null,normalized text,
 source_status text not null check(source_status='UNTRUSTED'),run_id text,pass_number integer check(pass_number>0),
 prior_id text,check(run_id is null or pass_number is not null),check(prior_id is not evidence_id),
 unique(invoice_id,version,evidence_id),{VERSION},foreign key(invoice_id,version,run_id) references run(invoice_id,version,run_id),
 foreign key(invoice_id,version,prior_id) {EVIDENCE}) strict;
create table field_observation(observation_id text primary key,{SUBJECT},field_path text not null,
 pass_number integer not null check(pass_number>0),proposed_id text not null,accepted_id text,{VERSION},
 foreign key(invoice_id,version,proposed_id) {EVIDENCE},foreign key(invoice_id,version,accepted_id) {EVIDENCE}) strict;
create table finding(finding_id text primary key,{SUBJECT},code text not null,severity text not null,
 blocking integer not null check(blocking in (0,1)),evidence_id text, active integer not null default 1,
 disposition text,unique(invoice_id,version,finding_id),{VERSION},foreign key(invoice_id,version,evidence_id) {EVIDENCE}) strict;
create index open_blockers on finding(invoice_id,version) where active=1 and blocking=1;
create table security_occurrence(occurrence_id text primary key,{SUBJECT},finding_id text not null,
 evidence_id text not null,digest text not null,start integer not null check(start>=0),end integer not null check(end>start),
 reason text not null,foreign key(invoice_id,version,finding_id) references finding(invoice_id,version,finding_id),
 foreign key(invoice_id,version,evidence_id) {EVIDENCE},unique(finding_id,invoice_id,version,evidence_id,digest,start,end,reason)) strict;
create table payment(payment_id text primary key,{SUBJECT},canonical_id text not null,amount_minor integer not null check(amount_minor>0),
 currency text not null check(currency='USD'),payee_id text not null,account_ref text not null,
 schedule_revision integer not null check(schedule_revision>0),state text not null check(state in {labels(Payment)}),
 bank_reference text,{VERSION},foreign key(invoice_id,canonical_id) references invoice(invoice_id,canonical_id)) strict;
create table payment_attempt(attempt_id text primary key,payment_id text not null references payment,
 attempt_number integer not null check(attempt_number>0),observation text not null,recorded_at text not null) strict;
create table snapshot(ref text primary key,invoice_id text,version integer,facts text not null check(json_valid(facts)),check((invoice_id is null)=(version is null)),{VERSION}) strict;
create table audit_event(event_id integer primary key autoincrement,recorded_at text not null,
 entity text not null,subject text not null,invoice_id text,version integer,actor_kind text not null,
 actor_id text not null references actor,action text not null,reason text not null,correlation_id text not null,
 command_id text not null,run_id text,policy text not null references policy_revision,
 before_ref text references snapshot,after_ref text not null references snapshot,mode text not null,
 provenance text not null,sensitivity text not null,{VERSION},
 foreign key(invoice_id,version,run_id) references run(invoice_id,version,run_id)) strict;
create index history on audit_event(invoice_id,version,event_id);
create table command_result(actor_id text not null references actor,command_id text not null,
 fingerprint text not null,result_ref text not null references snapshot,event_id integer not null references audit_event,
 primary key(actor_id,command_id)) strict;
create table denial(correlation_id text primary key,actor_id text references actor,recorded_at text not null,code text not null) strict;
"""


def prohibit(table, operation, condition="1"):
    return f"""create trigger protect_{table}_{operation.split()[0]} before {operation} on {table}
 when {condition} begin select raise(abort,'immutable record'); end;
"""


for table in "actor document grant_record revocation policy_revision editor_exclusion evidence field_observation security_occurrence stage_result snapshot command_result audit_event denial payment_attempt".split():
    APP += prohibit(table, "update") + prohibit(table, "delete")

sealed = "exists(select 1 from invoice_version where invoice_id={0}.invoice_id and version={0}.version and state='SEALED')"
APP += prohibit("invoice_version", "delete")
APP += prohibit(
    "invoice_version",
    "update",
    "old.state='SEALED' or old.invoice_id<>new.invoice_id or old.version<>new.version or old.document_id<>new.document_id",
)
APP += prohibit("invoice_version", "insert", "new.state<>'DRAFT'")
APP += prohibit("line_item", "insert", sealed.format("new"))
APP += prohibit("line_item", "delete", sealed.format("old"))
APP += prohibit("line_item", "update", sealed.format("old") + " or " + sealed.format("new"))
APP += prohibit("field_observation", "insert", sealed.format("new"))
APP += prohibit(
    "payment",
    "update of payment_id,invoice_id,version,canonical_id,amount_minor,currency,payee_id,account_ref",
)
APP += prohibit("payment", "delete")

APP += prohibit("finding", "delete")
APP += prohibit(
    "finding", "update of finding_id,invoice_id,version,code,severity,blocking,evidence_id"
)
APP += prohibit("invoice", "update of invoice_id,canonical_id")
APP += prohibit("invoice", "delete")

INTAKE = """
alter table upload_item add column classification text not null default 'UNASSESSED'
 check(classification in ('UNASSESSED','INVALID_FILE','NOT_AN_INVOICE','NEEDS_MANUAL_REVIEW','INVOICE'));
alter table upload_item add column intake_outcome text generated always as (outcome) virtual;
alter table upload_item add column revision integer not null default 0 check(revision>=0);
alter table upload_item add column prior_item_id text references upload_item;
alter table upload_item add column replacement_item_id text references upload_item;
alter table upload_item add column job_id text;
alter table upload_item add column task_id text references intake_task;
alter table upload_item add column digest text;
alter table upload_item add column next_action text;
alter table upload_item add column explanation text;
alter table upload_item add column rule_revision text;
alter table upload_item add column signals text not null default '{}' check(json_valid(signals));
create unique index intake_identity on upload_item(digest) where prior_item_id is null;
create table intake_task(task_id text primary key,item_id text not null references upload_item,
 owner text not null check(owner='AP'),opened_at text not null,closed_at text,closed_by text references actor) strict;
create unique index intake_open on intake_task(item_id) where closed_at is null;
create table parsed_source(document_id text primary key references document,
 parsed text not null check(json_valid(parsed))) strict;
create table upload_attempt(attempt_id text primary key,item_id text not null references upload_item,
 attempt_number integer not null check(attempt_number>0),action text not null,parent_attempt text references upload_attempt,
 reason_code text not null,recorded_at text not null,result_ref text not null references snapshot,
 unique(item_id,attempt_number)) strict;
"""
for table in ("upload_attempt", "parsed_source"):
    INTAKE += prohibit(table, "update") + prohibit(table, "delete")
INTAKE += prohibit("upload_item", "delete") + prohibit(
    "upload_item",
    "update of item_id,batch_id,ordinal,name,digest,prior_item_id,document_id,signals,rule_revision",
)

INVENTORY = """
create table inventory(item text primary key,stock integer not null check(stock>=0)) strict;
insert into inventory values ('WidgetA',15),('WidgetB',10),('GadgetX',5),('FakeItem',0);
"""

VALIDATION = f"""
create table supplier(supplier_id text primary key,display text unique not null,revision integer not null) strict;
insert into supplier values ('S01','Widgets Inc.',1),('S02','Precision Parts Ltd.',1),
 ('S03','Acme Industrial Supplies',1),('S04','Summit Manufacturing Co.',1),
 ('S05','Synthetic Supply',1),('S06','Atlas Industrial Supply',1);
create table payee_binding(supplier_id text references supplier, revision integer check(revision>0),
 payee_id text not null check(length(trim(payee_id))>0),account_ref text not null check(length(trim(account_ref))>0),
 suffix text not null check(length(suffix)=4),valid_from text not null,valid_until text check(valid_until>valid_from),
 provenance text not null,primary key(supplier_id,revision)) strict;
insert into payee_binding select supplier_id,1,'demo-'||supplier_id,'opaque-'||supplier_id,
 '0000','0001-01-01T00:00:00+00:00',null,'Synthetic-v1' from supplier;
create table validation_pass(ref text primary key,{SUBJECT},report text not null check(json_valid(report)),
 unique(invoice_id,version,ref),{VERSION}) strict;
create table validation_finding({SUBJECT},ref text not null,finding_id text primary key,
 foreign key(invoice_id,version,ref) references validation_pass(invoice_id,version,ref),
 foreign key(invoice_id,version,finding_id) references finding(invoice_id,version,finding_id)) strict;
create table match_case(case_id text primary key,a text not null,av integer not null,b text not null,bv integer not null,
 state text not null check(state in ('OPEN','RESOLVED')),check(a<b),
 foreign key(a,av) references invoice_version,foreign key(b,bv) references invoice_version) strict;
create unique index open_pair on match_case(a,av,b,bv) where state='OPEN';
create table comparison(case_id text not null references match_case,first_ref text not null references validation_pass,
 second_ref text not null references validation_pass,code text not null,recorded_at text not null,
 primary key(case_id,first_ref,second_ref)) strict;
create trigger scoped_comparison before insert on comparison
 when not exists(select 1 from match_case m join validation_pass p on (m.a,m.av)=(p.invoice_id,p.version)
 join validation_pass q on (m.b,m.bv)=(q.invoice_id,q.version)
 where m.case_id=new.case_id and p.ref=new.first_ref and q.ref=new.second_ref and m.state='OPEN')
 begin select raise(abort,'wrong comparison scope'); end;
"""
for table in ("supplier", "validation_pass", "validation_finding", "comparison"):
    VALIDATION += prohibit(table, "update") + prohibit(table, "delete")
VALIDATION += prohibit("payee_binding", "delete") + prohibit(
    "payee_binding",
    "update of supplier_id,revision,payee_id,account_ref,suffix,valid_from,provenance",
)

VALIDATION += prohibit("match_case", "delete") + prohibit(
    "match_case", "update of case_id,a,av,b,bv"
)

AGENTS = f"""
create table agent_state(run_id text primary key references run,{SUBJECT},
 validation_ref text not null,context text not null check(json_valid(context)),
 role text not null,pass_number integer not null default 1,repair integer not null default 0,
 used integer not null default 0,role_used integer not null default 0,
 reason text,unique(invoice_id,version,validation_ref),
 foreign key(invoice_id,version,run_id) references run(invoice_id,version,run_id),
 foreign key(invoice_id,version,validation_ref) references validation_pass(invoice_id,version,ref)) strict;
create table agent_turn(turn_id text primary key,run_id text not null references agent_state,
 checkpoint integer not null,role text not null,pass_number integer not null,repair integer not null,
 started text not null, unique(run_id,checkpoint)) strict;
create table tool_reservation(turn_id text primary key references agent_turn,
 request text not null check(json_valid(request)),remaining integer not null) strict;
create table tool_call(turn_id text primary key references tool_reservation,
 status text not null,duration_ns integer not null,reference text unique not null,
 result text not null check(json_valid(result))) strict;
create table verification_intent({SUBJECT},finding_id text not null,party text not null,
 turn_id text not null references agent_turn,primary key(invoice_id,version,finding_id,party),
 foreign key(invoice_id,version,finding_id) references finding(invoice_id,version,finding_id)) strict;
create table stale_turn(turn_id text references agent_turn,generation integer,recorded_at text not null,
 primary key(turn_id,generation)) strict;
create index agent_sources on evidence(run_id,pass_number);
"""
for table in "agent_turn tool_reservation tool_call verification_intent stale_turn".split():
    AGENTS += prohibit(table, "update") + prohibit(table, "delete")

USAGE = """
create table call_usage(call_id text primary key,turn_id text not null references agent_turn,
 attempt integer not null check(attempt between 1 and 3),cause text not null,model text not null,
 rates text,event_id integer unique not null references audit_event,unique(turn_id,attempt)) strict;
create table call_outcome(call_id text primary key references call_usage,
 status text not null,http_status integer,latency_ms integer not null,provider_ref text,usage text not null,
 event_id integer unique not null references audit_event) strict;
create table call_settlement(call_id text primary key references call_usage,
 delivery text unique not null,usage text not null,event_id integer unique not null references audit_event) strict;
create table provider_tool(turn_id text primary key references tool_reservation,
 provider_call text unique not null) strict;
"""
for table in "call_usage call_outcome call_settlement provider_tool".split():
    USAGE += prohibit(table, "update") + prohibit(table, "delete")

APPROVAL = f"""
create table authorization_basis(basis_id text primary key,{SUBJECT},run_id text not null,
 validation_ref text not null,policy text not null references policy_revision,
 bundle text not null check(json_valid(bundle)),{VERSION},
 foreign key(invoice_id,version,run_id) references run(invoice_id,version,run_id),
 foreign key(invoice_id,version,validation_ref) references validation_pass(invoice_id,version,ref)) strict;
create table approval_round(round_id text primary key,basis_id text unique not null references authorization_basis,
 level integer not null check(level between 1 and 3),
 state text not null check(state in ('AUTO_APPROVED','WAIT_AP','WAIT_VP','APPROVED','RETURNED','REJECTED','INVALIDATED')),
 reason text,opened_at text not null) strict;
create table decision(round_id text not null references approval_round,step text not null check(step in ('AP','VP')),
 actor_id text not null references actor,grant_id text not null,revision integer not null,
 scope text not null,valid_from text not null,valid_until text,outcome text not null check(outcome in ('approve','return','reject')),
 reason text not null,requested text,recorded_at text not null,reviewed_revision integer not null,
 primary key(round_id,step),unique(round_id,actor_id),foreign key(grant_id,revision) references grant_record) strict;
create index basis_version on authorization_basis(invoice_id,version);
"""
for table in ("authorization_basis", "decision"):
    APPROVAL += prohibit(table, "update") + prohibit(table, "delete")
APPROVAL += prohibit("approval_round", "delete") + prohibit(
    "approval_round", "update of round_id,basis_id,level,opened_at"
)

PAYMENTS = (
    """
create unique index payment_per_version on payment(invoice_id,version);
create unique index one_open_or_paid_obligation on payment(canonical_id) where state not in ('CANCELLED','FAILED');
create unique index payment_attempt_once on payment_attempt(payment_id,attempt_number);
create table dispatch_request(actor_id text not null references actor,command_id text not null,
 fingerprint text not null,attempt_id text not null unique references payment_attempt,primary key(actor_id,command_id)) strict;
create trigger reserved_command before insert on command_result
 when exists(select 1 from dispatch_request where actor_id=new.actor_id and command_id=new.command_id
 and fingerprint<>new.fingerprint) begin select raise(abort,'reserved key'); end;
create trigger payment_start before insert on payment when new.state<>'PLANNED' or new.bank_reference is not null
 begin select raise(abort,'invalid plan'); end;
create table payment_observation(id integer primary key,attempt_id text not null references payment_attempt,
 source text not null check(source in ('submit','lookup')),observed_at text not null,
 outcome text not null,state text not null,provider_ref text,settled_at text,retry_at text) strict;
create table dispatch_control(singleton integer primary key check(singleton=1),
 ledger_id text not null, location text not null, paused integer not null default 0 check(paused in (0,1))) strict;
create trigger payment_progress before update of state,bank_reference on payment
when not ((old.state in ('PLANNED','RETRYABLE') and new.state in ('CANCELLED','DISPATCHING'))
 or (old.state in ('DISPATCHING','UNKNOWN') and new.state in ('UNKNOWN','RETRYABLE','FAILED','PAID')))
 or (new.state='PAID')<>(new.bank_reference is not null)
begin select raise(abort,'invalid payment transition'); end;
"""
    + prohibit("dispatch_request", "update")
    + prohibit("dispatch_request", "delete")
    + prohibit("payment_observation", "update")
    + prohibit("payment_observation", "delete")
    + prohibit("dispatch_control", "update of ledger_id,location")
    + prohibit("dispatch_control", "delete")
)

BANK = """
create table ledger(ledger_id text primary key) strict;
insert into ledger values(lower(hex(randomblob(16))));
create table transfer(payment_id text primary key,payload text not null,unique(payment_id,payload)) strict;
create table journal(sequence integer primary key,payment_id text not null,payload text not null,
 attempt integer not null check(attempt between 1 and 3),outcome text not null check(outcome in ('PAID','RETRYABLE','DECLINED','PENDING')),
 provider_ref text not null unique, recorded_at text not null,
 settled_at text generated always as (case when outcome='PAID' then recorded_at end) stored,
 unique(payment_id,attempt),foreign key(payment_id,payload) references transfer(payment_id,payload)) strict;
create unique index single_debit on journal(payment_id) where outcome='PAID';
"""
for table in ("ledger", "transfer", "journal"):
    BANK += prohibit(table, "update") + prohibit(table, "delete")

WORK = (
    """
create table heartbeat(worker text primary key, seen text not null) strict;
create table identity_switch(id text primary key, previous text not null, actor text not null, at text not null) strict;
create table work(
 event_id integer primary key references audit_event, invoice_id text not null,
 version integer not null, revision integer not null, stage text not null,
 checkpoint integer not null, run_id text, state text not null check(state in
 ('READY','LEASED','DONE','RETRY_WAIT','NEEDS_HUMAN','DEAD_LETTER')),
 owner text, epoch integer not null default 0, expires real, attempts integer not null default 0
 check(attempts between 0 and 3), available real not null default 0, due text, reason text,
 unique(invoice_id,version,revision)) strict;
create index work_ready on work(state,available);
create table pending_work(event_id integer primary key) strict;
create trigger enqueue after insert on audit_event
 when new.invoice_id is not null and new.entity in ('invoice','run','payment')
 begin insert into pending_work values(new.event_id); end;
insert into pending_work select max(event_id) from audit_event where invoice_id is not null
 and entity in ('invoice','run','payment') group by invoice_id;
"""
    + prohibit("identity_switch", "update")
    + prohibit("identity_switch", "delete")
)

OPERATIONS = """
insert into grant_record select lower(hex(randomblob(16))),1,actor_id,'assign','*','0001-01-01T00:00:00+00:00',null
 from actor where role='AP Manager' and kind='Synthetic';
create table batch(batch_id text primary key, actor text not null, email text, parent text references upload_item) strict;
create table task(task_id text primary key,subject text not null,kind text not null,version integer,owner text references actor,
 revision integer not null default 1,opened text not null,closed text) strict;
create unique index open_task on task(subject,kind,version) where closed is null;
create table notice(id text primary key,task_id text references task,recipient text references actor,
 event integer references audit_event,seen text,unique(event,recipient)) strict;
create table ruling(case_id text primary key references match_case,decision text, survivor text references invoice,
 retired text unique references invoice, incident text, actor text, reason text, recorded text) strict;
create table factors(case_id text references match_case,first_ref text,second_ref text,details text,primary key(case_id,first_ref,second_ref)) strict;
"""
for table in ("batch", "ruling", "factors"):
    OPERATIONS += prohibit(table, "update") + prohibit(table, "delete")

VERIFICATION = f"""
create table case_entry(id text primary key,{SUBJECT}, actor text not null references actor,
 recorded text not null,revision integer not null,data text not null check(json_valid(data)),{VERSION}) strict;
create index case_subject on case_entry(invoice_id,version);
create table sample({SUBJECT},draw integer not null check(draw between 0 and 9999),
 rate integer not null check(rate between 0 and 10000), primary key(invoice_id,version),{VERSION}) strict;
create table scrutiny({SUBJECT},rate integer not null check(rate between 0 and 10000),
 primary key(invoice_id,version,rate),{VERSION}) strict;
"""
for table in ("case_entry", "sample", "scrutiny"):
    VERIFICATION += prohibit(table, "update") + prohibit(table, "delete")

# Retain every exhausted operation while allowing a new lease at the same revision.
SUPPORT = (
    """
alter table work rename to prior_work;
drop index work_ready;
"""
    + WORK[WORK.index("create table work(") : WORK.index("create table pending_work")].replace(
        "unique(invoice_id,version,revision)",
        "operation integer not null default 0, unique(invoice_id,version,revision,operation)",
    )
    + """
insert into work select *,0 from prior_work;
drop table prior_work;
create table allowance(call_id text primary key,invoice_id text not null references invoice,
 ceiling integer not null check(ceiling>0),policy text not null) strict;
create table consumed(call_id text primary key references allowance, tokens integer not null check(tokens>=0), proof text not null) strict;
insert into allowance select call_id,invoice_id,1000000,'legacy' from call_usage join audit_event using(event_id);
insert into consumed select call_id, i+o,'legacy' from (
 select a.call_id,json_extract(json_patch(coalesce(b.usage,'{}'),coalesce(c.usage,'{}')),'$.input_tokens') i,
 json_extract(json_patch(coalesce(b.usage,'{}'),coalesce(c.usage,'{}')),'$.output_tokens') o
 from call_usage a left join call_outcome b using(call_id) left join call_settlement c using(call_id))
 where i is not null and o is not null;
create table support(id text primary key,event integer unique references audit_event,kind text,actor text,
 invoice_id text references invoice,version integer,run_id text references run,recorded text,
 before_ref text,after_ref text,data text, parent text,unique(kind,parent)) strict;
create table recording(run_id text primary key references run,author text,manifest text) strict;
create table vetted(run_id text primary key references recording,reviewer text,reviewed text) strict;
"""
)
for table in ("allowance", "consumed", "support", "recording", "vetted"):
    SUPPORT += prohibit(table, "update") + prohibit(table, "delete")
SUPPORT += """
insert or ignore into actor values('it_peer','IT','Synthetic');
insert into grant_record select lower(hex(randomblob(16))),1,'it_peer',cap,'*','0001-01-01T00:00:00+00:00',null
from (select 'inspect_jobs' as cap union select 'recover') where not exists(select 1 from grant_record where actor_id='it_peer' and capability=cap);
"""

CONTROLS = """
create table control_log(id text primary key, area text, action text, data text check(json_valid(data))) strict;
create table inception(canonical_id text primary key, revision integer) strict;
insert into inception select canonical_id,0 from obligation_control;
create trigger policy_start after insert on obligation_control begin
 insert into inception values(new.canonical_id,(select count(*) from control_log
 where area='business' and json_extract(data,'$.status')='ACTIVE'));
end;
create table assessment(id text primary key, original text, result text,request text unique,digest text) strict;
create table takeover(invoice_id text,version integer,action text,reference text,actor text,recorded text) strict;
insert into grant_record select lower(hex(randomblob(16))),1,actor_id,cap,'*','0001-01-01T00:00:00+00:00',null
from actor cross join (select 'business' cap union select 'technical' union select 'operate' union select 'adjust_plan')
where (actor_id in ('manager','vp') and cap='business')
or (actor_id in ('it','it_peer') and cap in ('technical','operate'))
or (actor_id='manager' and cap='adjust_plan');
"""
for table in ("control_log", "inception", "assessment", "takeover"):
    CONTROLS += prohibit(table, "update") + prohibit(table, "delete")

SCHEDULE = """
create table payment_schedule(payment_id text references payment,revision integer,
 data text not null check(json_valid(data)),primary key(payment_id,revision)) strict;
create table investigation(payment_id text references payment,actor text,kind text,
 recorded text,note text) strict;
"""
for table in ("payment_schedule", "investigation"):
    SCHEDULE += prohibit(table, "update") + prohibit(table, "delete")

BLIND = """
create table frozen_case(id text primary key references assessment, facts text, format text,
 candidate text, deferred integer) strict;
create table assignment(id text primary key, source text references frozen_case, reviewer text references actor,
 version integer, unique(source,reviewer,version)) strict;
create table response(id text primary key references assignment, reviewer text, version integer,
 answer text, recorded text, request text unique, unique(id,reviewer,version)) strict;
create table ai_lock(source text primary key references frozen_case, recorded text, request text unique) strict;
create table audit_frame(id text primary key, seed integer, population text, recorded text, request text unique) strict;
"""
for table in ("frozen_case", "assignment", "response", "ai_lock", "audit_frame"):
    BLIND += prohibit(table, "update") + prohibit(table, "delete")

REPORTING = """
create table task_transition(
 task_id text references task,phase text check(phase in ('opened','closed')),
 event_id integer not null references audit_event,primary key(task_id,phase)
) strict;
create unique index synthetic_source on audit_event(subject) where entity='synthetic_finance';
"""
REPORTING += prohibit("task_transition", "update") + prohibit("task_transition", "delete")

EXPORTS = """
insert into grant_record
select lower(hex(randomblob(16))),1,actor_id,
case actor_id when 'cfo' then 'export_executive' else 'export_audit' end,
'*','0001-01-01T00:00:00+00:00',null
from actor where actor_id in ('cfo','auditor');
"""

RECOVERY = """
create table monthly(call_id text primary key references allowance, instant text not null,
 period text not null, zone text not null, revision integer not null, maximum_fee text) strict;
create table recovery(snapshot text primary key, generation integer not null, cutoff integer not null, checked integer, issues text not null) strict;
create table recovery_log(id integer primary key, actor text not null, recorded text not null, evidence text not null) strict;
"""
for table in ("monthly", "recovery_log"):
    RECOVERY += prohibit(table, "update") + prohibit(table, "delete")

FENCE = """
create table ownership(id integer primary key check(id=1), location text not null, generation integer not null) strict;
create table backup_registry(digest text primary key,location text not null) strict;
create table highwater(id integer primary key, sequence integer not null) strict;
insert into highwater select 1,coalesce(max(sequence),0) from journal;
create trigger watermark after insert on journal begin update highwater set sequence=new.sequence; end;
"""

FENCE += (
    prohibit("ownership", "delete")
    + prohibit("backup_registry", "update")
    + prohibit("backup_registry", "delete")
)
