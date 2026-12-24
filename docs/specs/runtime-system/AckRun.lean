import JsonTree
import Settlement

namespace Runtime.Settlement
open Runtime.Data Runtime.Journal Runtime.Ingress Runtime.Bridge Runtime.Json

-- Interval with a live exclusive controller and no outside writers.
-- The same four tables, including payloads, are threaded across every call.
structure Message where
  raw : ByteArray
  sdk : String → Option View
  limit : Nat
  details : Metadata
  checks : Bool
  finish : EndAck
  faults : Fault

def fromWire (m : Message) := dispatch (codec m.limit m.sdk) m.raw

def req (m : Message) : Request :=
  ⟨fromWire m,0,.normal,(fromWire m).isSome,m.details,m.checks,m.finish⟩

def live (t : Tables) : Session := ⟨t.disk,some 0⟩
def call (t : Tables) (m : Message) := attempt (live t) (req m)

-- The two result bits distinguish durable effects from confirmation seen
-- at the client. A lost reply cannot turn a committed delete into rollback.
structure Reply where
  committed : Bool
  confirmed : Bool
  deriving DecidableEq

def execute (t : Tables) (m : Message) : Tables × Reply :=
  let c := call t m
  let q := t.disk.queue
  if (c.attempt q).durable && q.head? == some c.number then
    let result := tx t c.number m.faults
    (result.1,⟨result.2,result.2 && client c.number
      (if m.finish == .returned then some c.number else none)⟩)
  else (t,⟨false,false⟩)

def RequestFor (m : Message) (n : Nat) :=
  ∃ s v, m.raw.data.toList.getLast? = some 10 ∧ s.toUTF8 = m.raw ∧
    Document m.limit s v ∧ Everywhere v ∧ Envelope v ∧ m.sdk s = some (original v) ∧
    (v.field "params").field "name" = .text "ack_runtime_result" ∧
    (v.field "params").field "arguments" = .object [("receipt_id",.integer n)] ∧
    1 ≤ n ∧ n ≤ 9223372036854775807

def Ready (t : Tables) (m : Message) (n : Nat) :=
  t.disk.queue.head? = some n ∧ RequestFor m n ∧ m.finish ≠ .abort ∧ m.checks = true ∧
  (∀ r ∈ t.disk.rows, linkError t.disk.queue r = false) ∧
  ∃ v, t.disk.payload n = some v ∧ Everywhere v ∧ Receipt v n ∧
    listed v = selected t.disk.rows n ∧ metaOK m.details t.disk n v = true

theorem wireGate (m : Message) (n : Nat) :
    RequestFor m n ↔ ∃ v, gate (req m) = some v ∧ argument v = .integer n := by
  constructor
  · rintro ⟨s,v,lf,bytes,doc,clean,env,sdk,name,args,lo,hi⟩
    have read : fromWire m = some v := (textToTool ..).mpr ⟨s,lf,bytes,doc,clean,env,sdk⟩
    refine ⟨v,Option.filter_eq_some_iff.mpr ⟨(parsedExact ..).mpr ⟨read,clean⟩,?_⟩,?_⟩
    · exact (ackEnvelope ..).mpr ⟨by simp [req,read],env.1,name,_,args,by omega,by omega⟩
    · rw [argument,args]; rfl
  · rintro ⟨v,h,id⟩
    obtain ⟨p,r⟩ := Option.filter_eq_some_iff.mp h
    obtain ⟨wire,clean⟩ := (parsedExact ..).mp p
    obtain ⟨s,lf,bytes,doc,_,env,sdk⟩ := (textToTool m.limit m.sdk m.raw v).mp wire
    obtain ⟨args,lo,hi⟩ := originalId _ _ _ r id
    exact ⟨s,v,lf,bytes,doc,clean,env,sdk,((ackEnvelope ..).mp r).2.2.1,args,by omega,by omega⟩

theorem livePrepare (t : Tables) (m : Message) :
    prepare (live t) (req m) = (live t,(gate (req m)).isSome) := by
  unfold prepare
  cases h : (gate (req m)).isSome <;> rfl

theorem readyExact (t : Tables) (m : Message) :
    Authorized t.disk.queue (call t m) ↔ ∃ n, Ready t m n := by
  simp only [Authorized,call,attempt,livePrepare,Ready,wireGate]
  constructor
  · rintro ⟨n,v,head,arg,body,receipt,finish⟩
    cases h : gate (req m) with
    | none => simp [h] at finish
    | some frame =>
      obtain ⟨links,⟨payload,clean⟩,batch,more,info⟩ := (checkedExact ..).mp body
      exact ⟨n,head,⟨frame,rfl,by simpa [h] using arg⟩,by rw [h] at finish; exact finish,
        more,links,v,payload,clean,receipt,batch,info⟩
  · rintro ⟨n,head,⟨frame,line,id⟩,finish,more,links,v,payload,clean,receipt,batch,info⟩
    exact ⟨n,v,head,by simp [line,id],(checkedExact ..).mpr ⟨links,⟨payload,clean⟩,batch,more,info⟩,
      receipt,by simp [line]; exact finish⟩

def Permit (t : Tables) (m : Message) (n : Nat) := Ready t m n ∧ Complete t n m.faults

theorem rawSettlement (t : Tables) (m : Message) (u : Unique t) :
    (∀ n, Permit t m n → execute t m = (target t n,⟨true,m.finish == .returned⟩)) ∧
    ((¬ ∃ n, Permit t m n) → execute t m = (t,⟨false,false⟩)) := by
  unfold execute
  simp only [authorizedExact,readyExact]
  split
  · rename_i yes
    rw [authorizedExact,readyExact] at yes
    obtain ⟨n,ready⟩ := yes
    have auth := (readyExact ..).mpr ⟨n,ready⟩
    have hd := eq_of_beq (Bool.and_eq_true_iff.mp ((authorizedExact ..).mpr auth)).2
    have eq := Option.some.inj (hd.symm.trans ready.1)
    have pos : 0 < n := by
      obtain ⟨_,_,_,_,_,_,_,_,_,_,lo,_⟩ := ready.2.1
      omega
    rw [eq]
    have proof := settlementExact t n m.faults u ready.1
    constructor
    · rintro k ⟨r,f⟩
      have same := Option.some.inj (r.1.symm.trans ready.1)
      subst k
      rw [proof.1 f]
      cases m.finish <;> simp [client,successExact,refusalExact,pos]
    · intro bad
      rw [proof.2 (fun f => bad ⟨n,ready,f⟩)]
      rfl
  · rename_i no
    rw [authorizedExact,readyExact] at no
    exact ⟨fun n h => (no ⟨n,h.1⟩).elim,fun _ => rfl⟩

def play (t : Tables) : List Message → Tables × List Reply
  | [] => (t,[])
  | m :: ms =>
    let step := execute t m
    let tail := play step.1 ms
    (tail.1,step.2 :: tail.2)

inductive History : Tables → List Message → Tables → List Reply → Prop where
  | done (t) : History t [] t []
  | commit {t m ms n last rs} : Permit t m n → History (target t n) ms last rs →
      History t (m :: ms) last (⟨true,m.finish == .returned⟩ :: rs)
  | retain {t m ms last rs} : (¬ ∃ n, Permit t m n) → History t ms last rs →
      History t (m :: ms) last (⟨false,false⟩ :: rs)

theorem targetUnique (t : Tables) (n : Nat) (u : Unique t) : Unique (target t n) :=
  ⟨u.1.sublist (List.tail_sublist _),u.2.1.sublist (List.filter_sublist.map _),
    u.2.2.sublist List.filter_sublist⟩

theorem historyExact (t : Tables) (ms : List Message) (last : Tables) (rs : List Reply)
    (u : Unique t) : play t ms = (last,rs) ↔ History t ms last rs := by
  constructor
  · induction ms generalizing t rs with
    | nil => intro h; cases h; exact .done _
    | cons m ms ih =>
      by_cases permit : ∃ n, Permit t m n
      · obtain ⟨n,p⟩ := permit
        simp only [play,(rawSettlement t m u).1 n p]
        cases h : play (target t n) ms with
        | mk final replies =>
          intro eq
          cases eq
          exact .commit p (ih _ _ (targetUnique _ _ u) h)
      · rw [play,(rawSettlement t m u).2 permit]
        cases h : play t ms with
        | mk final replies =>
          intro eq
          cases eq
          exact .retain permit (ih _ _ u h)
  · intro h
    induction h with
    | done => rfl
    | commit p _ ih =>
      simp only [play,(rawSettlement _ _ u).1 _ p,ih (targetUnique _ _ u)]
    | retain p _ ih =>
      simp only [play,(rawSettlement _ _ u).2 p,ih u]

end Runtime.Settlement
