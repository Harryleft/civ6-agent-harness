import StatusReads

namespace Runtime.Snapshot
open Runtime.Data Runtime.Ingress Runtime.Effects Runtime.Signals

-- Declarative snapshot. Only active rows may contribute witnesses.
def active (d : Database) := d.ordered.filter (·.retiredBy.isNone)

def relevant (d : Database) := !(active d).isEmpty && d.receipt.isNone

def broken (d : Database) := d.badRows || d.badDelivery ||
  (relevant d && (d.badSchema || (d.schema && d.badJoin)))

def expected (d : Database) : View :=
  ⟨active d, d.receipt, fun k =>
    if relevant d && d.schema && (active d).any (·.key == k) then d.native k else none, broken d⟩

theorem joinExact (d : Database) (k : Nat) :
    d.ordered.any (fun r => joins r k) = (active d).any (·.key == k) := by
  apply Bool.eq_iff_iff.mpr
  simp [active,joins]
  grind

def pinned (d : Database) : Machine :=
  ⟨true,some d,false,⟨active d,none,fun _ => none,d.badRows⟩⟩

theorem firstRead (mode : Access) (t : Timeline) :
    snapshot mode t = ([Op.delivery,.schema,.join].foldl (execute joins t) (pinned t.first)).view := by
  cases mode <;> rfl

-- A concurrent commit cannot change any following SELECT, even if a
-- later step is repeated, fails, or short circuits the rest of the query.
theorem pinnedTrace (t u : Timeline) (s : Machine) (d : Database)
    (inside : s.transaction = true) (pin : s.pinned = some d) (ops : List Op) :
    ops.foldl (execute joins t) s = ops.foldl (execute joins u) s := by
  induction ops generalizing s with
  | nil => rfl
  | cons a ops ih =>
    have step : execute joins t s a = execute joins u s a := by
      cases a <;> simp [execute,pin]
    rw [List.foldl_cons,List.foldl_cons,step]
    apply ih
    · cases a <;> simp [execute,inside] <;> split <;> simp_all [execute] <;> split <;> simp [inside]
    · cases a <;> simp [execute,pin,inside] <;> split <;> simp_all [execute] <;> split <;> simp [pin]

theorem singleVersion (mode : Access) (t : Timeline) :
    snapshot mode t = snapshot mode ⟨t.first,t.first,t.first,t.first⟩ := by
  rw [firstRead,firstRead]
  exact congrArg Machine.view (pinnedTrace _ _ _ t.first rfl rfl _)

theorem snapshotExact (mode : Access) (t : Timeline) :
    let v := snapshot mode t
    v.failed = broken t.first ∧ (v.failed = false → v = expected t.first) := by
  rw [firstRead]
  cases t with
  | mk d a b c =>
    simp only [List.foldl_cons,List.foldl_nil]
    cases rows : d.badRows
    · cases delivery : d.badDelivery
      · cases empty : (active d).isEmpty <;> cases receipt : d.receipt
        · cases schema : d.badSchema <;> cases table : d.schema <;>
            simp only [execute,pinned,rows,delivery,empty,receipt,schema,table,Option.getD_some,
              Option.isSome_none,Option.isNone_none,Bool.false_eq_true,Bool.false_or,Bool.not_false,
              Bool.not_true,ite_true,ite_false,expected,broken,relevant,joinExact] <;> simp
        all_goals
          simp only [execute,pinned,rows,delivery,empty,receipt,Option.getD_some,Option.isSome_none,
            Option.isSome_some,Bool.false_eq_true,Bool.false_or,Bool.true_or,Bool.not_false,
            ite_true,ite_false,expected,broken,relevant] <;> simp
      · simp [execute,pinned,rows,delivery,broken]
    · simp [execute,pinned,rows,broken]

theorem ownerUpdate (session : String) (epoch : Option Nat) (o : Owner) (xs : List Record) (u : Update) :
    attach session epoch o xs = some u ↔
      ∃ k r, o.key = some k ∧ xs.reverse.find? (·.key == k) = some r ∧
        r.session = session ∧ some r.epoch = epoch ∧
        ((o.kind = "action" ∧ (∃ tok, o.token = some tok ∧ r.token = some tok ∧ hex32 tok) ∧
          u = ⟨r.state,r.client,r.confirmations,none⟩) ∨
         (o.kind ≠ "action" ∧ u = ⟨r.state,none,none,if o.kind == "handoff" then hotseat r.tool else none⟩)) := by
  cases key : o.key with
  | none => simp [attach,key]
  | some k =>
    cases found : xs.reverse.find? (·.key == k) with
    | none => simp [attach,key,found]
    | some r =>
      cases tok : o.token <;> simp [attach,key,found,reject,tok] <;> grind

def Matches (r : Record) (w : Value) : Prop :=
  w.isObject = true ∧
  (w.has "scope_invalid" = false ∨ w.field "scope_invalid" = .flag false) ∧
  (w.has "probe_open" = false ∨ w.field "probe_open" = .flag false) ∧
  ∃ key, w.field "request_id" = .text key ∧ hex32 key = true ∧ r.token = some key

theorem witnessFields (v : View) (m : Memory) (r : Record) :
    (project v m r).witness = true ↔
      ∃ w, v.witness r.key = some (some w) ∧ Everywhere w ∧ Matches r w := by
  have key (x : Value) :
      ((stringKey x).any hex32 = true ∧ stringKey x = r.token) ↔
        ∃ k, x = .text k ∧ hex32 k = true ∧ r.token = some k := by
    cases x <;> simp [stringKey] <;> grind
  cases h : v.witness r.key with
  | none => simp [project,h,Candidate.witness,probeGuardExact,Value.isObject]
  | some raw =>
    cases p : parse raw with
    | none =>
      simp [project,h,p,Candidate.witness,probeGuardExact,Value.isObject]
      intro w eq clean
      exact absurd ((parsedExact raw w).mpr ⟨eq,clean⟩) (by simp [p])
    | some w =>
      obtain ⟨eq,clean⟩ := (parsedExact raw w).mp p
      subst raw
      simp [project,h,p,Candidate.witness,probeGuardExact,Matches,clean,defaultFalse,isFlagExact,key]
      grind

theorem exposedOnly (d : Database) (m : Memory) (r : Record)
    (ok : ((project (expected d) m r).witness = true)) :
    relevant d = true ∧ d.schema = true ∧ (∃ x ∈ active d, x.key = r.key) ∧
    ∃ w, d.native r.key = some (some w) ∧ Everywhere w ∧ Matches r w := by
  obtain ⟨w,h,clean,fields⟩ := (witnessFields _ _ _).mp ok
  simp [expected] at h
  grind

def Choice.pick : Choice → Option Candidate
  | .found c => some c
  | _ => none

theorem classifyExact (v : View) (m : Memory) (r : Record) :
    (classify v m r).pick =
      if (project v m r).row.orphan && candidate (project v m r) then some (project v m r) else none := by
  let c := project v m r
  have goal : candidate c = (c.row.old && supported c && c.witness) := rfl
  change (classify v m r).pick = if c.row.orphan && candidate c then some c else none
  rw [goal]
  by_cases ok : c.witness = true
  · obtain ⟨w,h,clean,valid⟩ := (witnessFields _ _ _).mp ok
    have p := (parsedExact (some w) w).mpr ⟨rfl,clean⟩
    simp only [classify,← show project v m r = c from rfl] at *
    simp [h,p,valid.1] at *
    grind [Choice.pick]
  · have no : (project v m r).witness = false := by exact Bool.eq_false_iff.mpr ok
    simp only [classify,no,Bool.false_eq_true,ite_false]
    split
    · simp [c,no,Choice.pick]
    · split
      · simp [c,no,Choice.pick]
      · split
        · simp [c,no,Choice.pick]
        · split <;> simp [c,no,Choice.pick]

theorem scanFailure (f : Record → Choice) (xs : List Record) :
    scanRows f xs = .fault ↔
    ∃ pre r rest, xs = pre ++ r :: rest ∧ (∀ x ∈ pre, f x = .skip) ∧ f r = .fault := by
  induction xs with
  | nil => simp [scanRows]
  | cons x xs ih =>
    constructor
    · intro h
      cases e : f x with
      | fault => exact ⟨[],x,xs,rfl,by simp,e⟩
      | found c => simp [scanRows,e] at h
      | skip =>
        obtain ⟨pre,r,rest,eq,all,bad⟩ := ih.mp (by simpa [scanRows,e] using h)
        exact ⟨x::pre,r,rest,by simp [eq],by simpa [e] using all,bad⟩
    · rintro ⟨pre,r,rest,eq,all,bad⟩
      cases pre with
      | nil => simp at eq; obtain ⟨rfl,rfl⟩ := eq; simp [scanRows,bad]
      | cons y ys =>
        simp at eq
        obtain ⟨rfl,rfl⟩ := eq
        have skip := all x (by simp)
        simp only [scanRows,skip]
        exact ih.mpr ⟨ys,r,rest,rfl,fun z mem => all z (by simp [mem]),bad⟩

theorem scanRefines (v : View) (m : Memory) (xs : List Record)
    (noError : scanRows (classify v m) xs ≠ .fault) :
    (scanRows (classify v m) xs).pick =
      ((xs.map (project v m)).filter (·.row.orphan)).find? candidate := by
  induction xs with
  | nil => rfl
  | cons r rs ih =>
    have one := classifyExact v m r
    cases val : classify v m r with
    | fault => simp [scanRows,val] at noError
    | skip =>
      simp [val,Choice.pick] at one
      simp only [scanRows,val]
      rw [ih (by simpa [scanRows,val] using noError)]
      simp [List.find?_filter,List.find?_cons]
      grind
    | found c =>
      simp [val,Choice.pick] at one
      simp [scanRows,val,List.find?_filter,List.find?_cons,Choice.pick]
      grind

theorem adviceRefines (v : View) (m : Memory) (ok : advise v m ≠ .fault) :
    (advise v m).pick = suggest m.pending v.receipt (v.rows.map (project v m)) := by
  unfold advise at ok
  unfold advise suggest
  split
  · rfl
  · exact scanRefines v m _ (by grind)

theorem failedRead (v : View) (m : Memory) :
    (respond v m).recovery = .unavailable ↔
      v.failed = true ∨
        (v.receipt = none ∧ available m.pending (v.rows.map (project v m)) = true ∧
         ∃ pre r rest, v.rows = pre ++ r :: rest ∧
           (∀ x ∈ pre, classify v m x = .skip) ∧ classify v m r = .fault) := by
  rw [← scanFailure]
  have normal : status true false v.receipt (v.rows.map fun r => (r.key, facts m r)) ≠ .unavailable := by
    cases v.receipt <;> simp [status] <;> split <;> simp
  have fault : (respond v m).recovery = .unavailable ↔ v.failed = true ∨ advise v m = .fault := by
    cases f : v.failed <;> cases a : advise v m <;> simp [respond,f,a,failure,normal]
  rw [fault]
  unfold advise
  cases v.receipt <;> cases available m.pending (v.rows.map (project v m)) <;> simp

theorem statusProjection (v : View) (m : Memory) (ok : (respond v m).recovery ≠ .unavailable) :
    (respond v m).recovery = status true false v.receipt (v.rows.map fun r => (r.key, facts m r)) ∧
    (respond v m).probe = (suggest m.pending v.receipt (v.rows.map (project v m))).map Candidate.key ∧
    (respond v m).updates = m.owners.map (fun o => attach m.session m.epoch o v.rows) := by
  have clean : advise v m ≠ .fault := by
    intro bad
    apply ok
    simp [respond,bad,failure]
  rw [← adviceRefines v m clean]
  cases h : v.failed <;> cases a : advise v m <;>
    simp_all [respond,Choice.pick,failure]

theorem fromVersion (mode : Access) (t : Timeline) (m : Memory) :
    respond (snapshot mode t) m = respond (expected t.first) m := by
  obtain ⟨same,clean⟩ := snapshotExact mode t
  cases bad : broken t.first with
  | false => rw [clean (same.trans bad)]
  | true =>
    have a : (snapshot mode t).failed = true := same.trans bad
    have b : (expected t.first).failed = true := bad
    simp [respond,a,b]

theorem adviceEvidence (mode : Access) (t : Timeline) (m : Memory) (k : Nat)
    (h : (respond (snapshot mode t) m).probe = some k) :
    ∃ r ∈ active t.first, r.key = k ∧ some r.epoch ≠ m.epoch ∧
      ∃ w, t.first.native k = some (some w) ∧ Everywhere w ∧ Matches r w := by
  rw [fromVersion] at h
  let v := expected t.first
  have good : (respond v m).recovery ≠ .unavailable := by
    change (respond v m).probe = some k at h
    cases b : v.failed <;> cases a : advise v m <;> simp [respond,b,a,failure] at h ⊢
    all_goals cases v.receipt <;> simp [status] <;> split <;> simp
  rw [(statusProjection v m good).2.1] at h
  obtain ⟨c,suggested,rfl⟩ := Option.map_eq_some_iff.mp h
  obtain ⟨_,_,_,ok,pre,post,eq,_⟩ := (firstProbe _ _ _ _).mp suggested
  have mem : c ∈ v.rows.map (project v m) := by rw [eq]; simp
  obtain ⟨r,member,rfl⟩ := List.mem_map.mp mem
  have valid := (candidateExact _).mpr ok
  have witness := (Bool.and_eq_true _ _ |>.mp valid.2).2
  have old : some r.epoch ≠ m.epoch := by simpa [project,facts] using ok.1
  exact ⟨r,member,rfl,old,(exposedOnly t.first m r witness).2.2.2⟩

theorem receiptPriority (mode : Access) (t : Timeline) (m : Memory) (k : Nat)
    (head : t.first.receipt = some k) :
    let rep := respond (snapshot mode t) m
    rep.probe = none ∧
      ((broken t.first = true ∧ rep.recovery = .unavailable) ∨
       (broken t.first = false ∧ rep.recovery = .settled k
           (((active t.first).filter fun r => (facts m r).orphan).map Record.key))) := by
  rw [fromVersion]
  have stop : advise (expected t.first) m = .skip := by simp [advise,expected,head]
  have keys (xs : List Record) :
      (((xs.map fun r => (r.key,facts m r)).filter fun x => x.2.orphan).map Prod.fst) =
        (xs.filter fun r => (facts m r).orphan).map Record.key := by
    induction xs with
    | nil => rfl
    | cons x xs ih => cases e : (facts m x).orphan <;> simp [e,ih]
  simp only [respond,stop]
  cases b : broken t.first <;> simp [expected,b,status,head,failure,keys]

-- The first SQL read is the linearization point for this status call.
-- The intervening observations range over all registered operations.
theorem visibleBarrier (q : List Nat) (os : List Journal.Observation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q)
    (bad : ∀ o ∈ os, o.operation.contract.val.kind = .ack →
      ∀ frame, o.request.line = some frame → Everywhere frame →
        (frame.field "params").field "arguments" ≠ .object [("receipt_id",.integer id)] ∨
          o.request.finish = .abort)
    (next : Boundary) (write : next.contract.val.kind = .write)
    (mode : Access) (t : Timeline) (m : Memory)
    (head : t.first.receipt = (Journal.finalQueue q os).head?) :
    let rep := respond (snapshot mode t) m
    Admission.observed next.contract.val (next.input (Journal.finalQueue q os)) = .blocked true ∧
      rep.probe = none ∧ (rep.recovery = .unavailable ∨
        ∃ k keys, t.first.receipt = some k ∧ rep.recovery = .settled k keys) := by
  obtain ⟨keep,block⟩ := Journal.malformedBarrier q os id unique present bad next write
  obtain ⟨k,h⟩ : ∃ k, t.first.receipt = some k := by
    rw [head]
    cases eq : Journal.finalQueue q os with
    | nil => simp [eq] at keep
    | cons a rest => exact ⟨a,rfl⟩
  obtain ⟨no,failed | ok⟩ := receiptPriority mode t m k h
  · exact ⟨block,no,.inl failed.2⟩
  · exact ⟨block,no,.inr ⟨k,_,h,ok.2⟩⟩

theorem malformedWitness (v : View) (m : Memory) (r : Record) :
    classify v m r = .fault ↔
      (facts m r).orphan = true ∧ some r.epoch ≠ m.epoch ∧ supported (project v m r) = true ∧
      ∃ raw, v.witness r.key = some raw ∧
        ¬ ∃ w, raw = some w ∧ Everywhere w ∧ w.isObject = true := by
  have same : (project v m r).row = facts m r := rfl
  have old : (facts m r).old = (some r.epoch != m.epoch) := rfl
  simp only [classify,same,old]
  cases val : v.witness r.key with
  | none => simp
  | some raw =>
    simp only [← and_assoc]
    have valid : (∃ w, raw = some w ∧ Everywhere w ∧ w.isObject = true) ↔
        ∃ w, parse raw = some w ∧ w.isObject = true := by simp [parsedExact,and_assoc]
    simp only [Option.some.injEq]
    cases p : parse raw <;> simp <;> grind

-- Lift the cursor, before Python dict construction, to the read program.
-- SQL selects active rows only. No truth of a business outcome is inferred
-- from the action label; its string conversion is an explicit input.
def recordOf (lower : Value → String) (v : Value) : Record :=
  { key := (key v).number.toNat
    retiredBy := none
    session := (stringKey (v.field "session_id")).getD ""
    epoch := (v.field "controller_epoch").number.toNat
    state := if (v.field "state").sameText "recorded" then .recorded
      else if (v.field "state").sameText "submitting" then .submitting else .unknown
    token := stringKey (v.field "action_request_id")
    client := stringKey (v.field "client_request_id")
    confirmations := if v.has "confirmation_client_request_ids" then
       some ((tokens v).items.filterMap stringKey) else none
    tool := (stringKey (v.field "tool")).getD ""
    action := lower ((v.field "arguments").field "action") }

def fromCells (t : Timeline) (lower : Value → String) (xs : List Columns.Cells) : Timeline :=
  let rows := Columns.cursor 0 xs
  {t with first := {t.first with ordered := (rows.getD []).map (recordOf lower),
                                  badRows := t.first.badRows || rows.isNone}}

theorem cursorFailure (mode : Access) (t : Timeline) (m : Memory) (lower : Value → String)
    (xs : List Columns.Cells) (rejects : Columns.cursor 0 xs = none) :
    respond (snapshot mode (fromCells t lower xs)) m = failure := by
  rw [fromVersion]
  simp [respond,expected,broken,fromCells,rejects]

theorem sqlEvidence (mode : Access) (t : Timeline) (m : Memory) (lower : Value → String)
    (xs : List Columns.Cells) (k : Nat)
    (h : (respond (snapshot mode (fromCells t lower xs)) m).probe = some k) :
    ∃ x ∈ xs, x.sql "id" = .integer k ∧
      ∃ w token, t.first.native k = some (some w) ∧ Everywhere w ∧
        w.field "request_id" = .text token ∧ hex32 token ∧
        x.present "action_request_id" ∧ x.sql "action_request_id" = .text token ∧
        (w.has "scope_invalid" = false ∨ w.field "scope_invalid" = .flag false) ∧
        (w.has "probe_open" = false ∨ w.field "probe_open" = .flag false) := by
  obtain ⟨r,mem,rfl,_,w,hw,clean,_,scope,openProbe,tok,req,hex,same⟩ :=
    adviceEvidence mode (fromCells t lower xs) m k h
  cases read : Columns.cursor 0 xs with
  | none => simp [active,fromCells,read] at mem
  | some vs =>
    simp only [active,fromCells,read,Option.getD_some,List.mem_filter,List.mem_map] at mem
    obtain ⟨⟨v,hv,rfl⟩,_⟩ := mem
    obtain ⟨x,hx,row⟩ := Columns.rowOrigin _ _ _ _ read hv
    obtain ⟨n,id,pos⟩ := ((Columns.requestExact _ _).mp row).1.2.2.1
    have raw : stringKey (v.field "action_request_id") = some tok := same
    rw [Columns.storedAction x v row] at raw
    have both : x.present "action_request_id" ∧ x.sql "action_request_id" = .text tok := by
      cases e : x.present "action_request_id" <;> cases f : x.sql "action_request_id" <;>
        simp_all only [Bool.false_eq_true,ite_false,ite_true,stringKey,reduceCtorEq,Option.some.injEq] <;> grind
    refine ⟨x,hx,?_,w,tok,hw,clean,req,hex,both.1,both.2,scope,openProbe⟩
    change x.sql "id" = .integer (key v).number.toNat
    rw [(Columns.fieldsExact x v row).1,id]
    simp [Value.number,Int.toNat_of_nonneg (by omega : 0 ≤ n)]

end Runtime.Snapshot
