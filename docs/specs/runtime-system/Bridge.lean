import Checked

namespace Runtime.Bridge
open Runtime.Data Runtime.Ingress Runtime.Journal Runtime.Project

theorem byteExact (raw : ByteArray) (s : String) :
    decode raw = some s ↔ raw.data.toList.getLast? = some 10 ∧ s.toUTF8 = raw := by
  unfold decode
  split
  · rename_i lf
    rw [beq_iff_eq] at lf
    rw [and_iff_right lf,Transport.utf8Bytes]
  · rename_i h
    rw [beq_iff_eq] at h
    simp only [h,false_and,reduceCtorEq]

theorem identicalExact (x : Value) : ∀ y, identical x y = true ↔ x = y := by
  apply Value.rec (motive_1 := fun x => ∀ y, identical x y = true ↔ x = y)
    (motive_2 := fun xs => ∀ ys, sameItems xs ys = true ↔ xs = ys)
    (motive_3 := fun xs => ∀ ys, sameFields xs ys = true ↔ xs = ys)
    (motive_4 := fun kv => ∀ y, identical kv.2 y = true ↔ kv.2 = y)
  · intro y; cases y <;> simp [identical]
  · intro a y; cases y <;> simp [identical]
  · intro a y; cases y <;> simp [identical]
  · intro a y; cases y <;> simp [identical]
  · intro a y; cases y <;> simp [identical]
  · intro xs ih y; cases y <;> simp [identical,ih]
  · intro xs ih y; cases y <;> simp [identical,ih]
  · intro ys; cases ys <;> simp [sameItems]
  · intro x xs ih rest ys; cases ys <;> simp [sameItems,ih,rest]
  · intro ys; cases ys <;> simp [sameFields]
  · intro pair xs ih rest ys
    obtain ⟨k,v⟩ := pair
    change ∀ y, identical v y = true ↔ v = y at ih
    cases ys with
    | nil => simp [sameFields]
    | cons pair ys =>
      obtain ⟨l,w⟩ := pair
      simp [sameFields,ih,rest]
  · intro _ _ ih; exact ih

def Envelope (v : Value) : Prop :=
  let p := v.field "params"
  let m := p.field "_meta"
  v.field "method" = .text "tools/call" ∧ v.field "jsonrpc" = .text "2.0" ∧
    ((v.field "id").isInt = true ∨ (v.field "id").isText = true) ∧
    v.has "result" = false ∧ v.has "error" = false ∧
    p.isObject = true ∧ (p.field "name").isText = true ∧ p.field "name" ≠ .text "" ∧
    (arguments v).isObject = true ∧ (p.has "_meta" = false ∨ m.isObject = true) ∧
    (m.has "civ6/requestId" = false ∨ ∃ s, token v = .text s ∧ hex32 s = true) ∧
    (p.field "meta").has "civ6/requestId" = false

def original (v : Value) : View :=
  ⟨v.field "id", (v.field "params").field "name", arguments v, token v⟩

theorem projectionExact (v : Value) (c : View) :
    accepts v c = true ↔ Envelope v ∧ original v = c := by
  have text (a : Value) (s : String) : a.sameText s = true ↔ a = .text s := by
    cases a <;> simp [Value.sameText]
  have good (a : Value) : goodToken a = true ↔ ∃ s, a = .text s ∧ hex32 s = true := by
    cases a <;> simp [goodToken]
  have emptyText (a : Value) : a.sameText "" = false ↔ a ≠ .text "" := by
    rw [← Bool.not_eq_true, text]
  cases c
  simp [accepts,Envelope,original,identicalExact,good,emptyText,text,and_assoc]

-- The lexer returns pairs before dictionary construction. The SDK may
-- fail or supply any projection. Only an exact match reaches the model.
structure Codec where
  lex : String → Option Value
  project : String → Option View

def dispatch (d : Codec) (raw : ByteArray) : Option Value :=
  (decode raw).bind fun s => (parse (d.lex s)).bind fun v => (d.project s).bind fun c =>
    if accepts v c then some v else none

def Origin (d : Codec) (raw : ByteArray) (v : Value) : Prop :=
  ∃ s, raw.data.toList.getLast? = some 10 ∧ s.toUTF8 = raw ∧ d.lex s = some v ∧
    Everywhere v ∧ Envelope v ∧ d.project s = some (original v)

theorem frameOrigin (d : Codec) (raw : ByteArray) (v : Value) :
    dispatch d raw = some v ↔ Origin d raw v := by
  unfold dispatch Origin
  simp only [Option.bind_eq_some_iff,byteExact,parsedExact]
  constructor
  · rintro ⟨s,⟨lf,bytes⟩,w,⟨lex,clean⟩,c,sdk,h⟩
    split at h
    · rename_i ok
      obtain ⟨valid,rfl⟩ := (projectionExact ..).mp ok
      cases h
      exact ⟨s,lf,bytes,lex,clean,valid,sdk⟩
    · contradiction
  · rintro ⟨s,lf,bytes,lex,clean,valid,sdk⟩
    exact ⟨s,⟨lf,bytes⟩,v,⟨lex,clean⟩,_,sdk,ite_eq_left ((projectionExact ..).mpr ⟨valid,rfl⟩)⟩

-- Variants such as unit_action/attack share a public tool name. The
-- selector comes from the bound arguments and is checked in Entry.lean.
def publicName (c : Contract) := String.ofList (c.name.toList.takeWhile (· != '/'))

theorem frameBinding (c : Contract) (member : c ∈ entries) :
    ∃ ps, (c.name,ps) ∈ Keywords.formalsByEntry ∧ Keywords.proper ps = true ∧
      ∀ d raw v xs ys, dispatch d raw = some v → (original v).name = .text (publicName c) →
        (original v).args = .object xs → Keywords.bind ps xs = some ys →
        Origin d raw v ∧ (v.field "params").field "name" = .text (publicName c) ∧
        ys.map Prod.fst = ps.map Keywords.Param.key ∧
        (∀ k a, (k,a) ∈ xs → (k,a) ∈ ys) ∧
        ∀ k a, (k,a) ∈ ys ↔ ∃ p ∈ ps, p.key = k ∧ Keywords.Source p xs a ∧
          p.shape.accepts a = true := by
  obtain ⟨ps,row,proper,safe⟩ := Keywords.allKeywordCalls c member
  refine ⟨ps,row,proper,?_⟩
  intro d raw v xs ys ok name _ bound
  exact ⟨(frameOrigin ..).mp ok,name,(safe xs ys bound).1,(safe xs ys bound).2,
    (Keywords.bindingExact ps xs ys bound).2⟩

structure Input where
  raw : ByteArray
  operation : Effects.Boundary
  snapshot : Session
  request : Request

def observe (d : Codec) (i : Input) : Observation :=
  let checked := dispatch d i.raw
  ⟨i.operation,i.snapshot,{i.request with line := checked, sdk := checked.isSome}⟩

theorem rejectedNoClaim (d : Codec) (i : Input) (s : Session)
    (bad : ¬ ∃ v, Origin d i.raw v) :
    prepare s (observe d i).request = (s,false) := by
  have rejected : dispatch d i.raw = none := by
    cases h : dispatch d i.raw with
    | none => rfl
    | some v => exact (bad ⟨v,(frameOrigin ..).mp h⟩).elim
  simp [observe,rejected,prepare,gate,parse]

def run (d : Codec) (q : List Nat) (xs : List Input) := finalQueue q (xs.map (observe d))

def AckSource (d : Codec) (i : Input) (v : Value) (n : Nat) : Prop :=
  Origin d i.raw v ∧ (original v).name = .text "ack_runtime_result" ∧
  (v.field "params").field "arguments" = .object [("receipt_id",.integer n)] ∧
  (original v).args = .object [("receipt_id",.integer n)] ∧
  1 ≤ (n : Int) ∧ (n : Int) ≤ 9223372036854775807 ∧ i.request.finish ≠ .abort

theorem suppliedObject (p : Value) (xs : Keywords.Args)
    (h : p.field "arguments" = .object xs) : p.has "arguments" = true := by
  cases p <;> simp [Value.field] at h
  rename_i fields
  cases e : fields.lookup "arguments" <;> simp [Value.has,e] at h ⊢

theorem byteLoss (d : Codec) (q : List Nat) (xs : List Input) (n : Nat)
    (unique : q.Nodup) (present : n ∈ q) (lost : n ∉ run d q xs) :
    ∃ before i after payload v, xs = before ++ i :: after ∧
      i.operation.contract.val.kind = .ack ∧ AckSource d i v n ∧
      Evidence ((observe d i).session (run d q before)) (observe d i).request n payload := by
  obtain ⟨bs,o,es,payload,v,eq,ack,ev,line,_,args,lo,hi⟩ :=
    onlyOriginalAck q (xs.map (observe d)) n unique present lost
  obtain ⟨before,tail,rfl,rfl,rest⟩ := List.map_eq_append_iff.mp eq
  obtain ⟨i,after,rfl,rfl,rfl⟩ := List.map_eq_cons_iff.mp rest
  have aux := ev
  obtain ⟨_,_,_,_,_,_,done,_,frame,raw,_,ok,_⟩ := aux
  rw [line] at raw
  cases raw
  have name := ((ackEnvelope ..).mp ok).2.2.1
  have supplied := suppliedObject _ _ args
  exact ⟨before,i,after,payload,v,rfl,ack,
    ⟨(frameOrigin ..).mp line,name,args,by simp [original,arguments,supplied,args],lo,hi,done⟩,ev⟩

theorem byteBarrier (d : Codec) (q : List Nat) (xs : List Input) (n : Nat)
    (unique : q.Nodup) (present : n ∈ q)
    (bad : ∀ i ∈ xs, i.operation.contract.val.kind = .ack → ∀ v, ¬ AckSource d i v n)
    (next : Effects.Boundary) (write : next.contract.val.kind = .write) :
    n ∈ run d q xs ∧ Admission.observed next.contract.val (next.input (run d q xs)) = .blocked true := by
  have remains : n ∈ run d q xs := by
    by_cases keep : n ∈ run d q xs
    · exact keep
    obtain ⟨_,i,_,_,v,rfl,ack,ok,_⟩ := byteLoss d q xs n unique present keep
    exact (bad i (by simp) ack v ok).elim
  exact ⟨remains,Effects.unacknowledgedBlocks _ [] n remains (by simp) next write⟩

open Runtime.Snapshot in
theorem byteStatus (d : Codec) (q : List Nat) (xs : List Input) (n : Nat)
    (unique : q.Nodup) (present : n ∈ q)
    (bad : ∀ i ∈ xs, i.operation.contract.val.kind = .ack → ∀ v, ¬ AckSource d i v n)
    (next : Effects.Boundary) (write : next.contract.val.kind = .write)
    (mode : Access) (t : Timeline) (m : Memory)
    (head : t.first.receipt = (run d q xs).head?) :
    let rep := respond (snapshot mode t) m
    Admission.observed next.contract.val (next.input (run d q xs)) = .blocked true ∧
      rep.probe = none ∧ (rep.recovery = .unavailable ∨
        ∃ k keys, t.first.receipt = some k ∧ rep.recovery = .settled k keys) := by
  obtain ⟨keep,block⟩ := byteBarrier d q xs n unique present bad next write
  obtain ⟨k,h⟩ : ∃ k, t.first.receipt = some k := by
    rw [head]
    cases eq : run d q xs with
    | nil => simp [eq] at keep
    | cons a rest => exact ⟨a,rfl⟩
  obtain ⟨no,failed | ok⟩ := receiptPriority mode t m k h
  · exact ⟨block,no,.inl failed.2⟩
  · exact ⟨block,no,.inr ⟨k,_,h,ok.2⟩⟩

end Runtime.Bridge
