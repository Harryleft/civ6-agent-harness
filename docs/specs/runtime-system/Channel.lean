import PacketStream

namespace Runtime.Transport

-- E1 describes the bytes belonging to an output value, never the result
-- of the project's collector. A context supplied by the runtime may be
-- absent, or a label without a separator or a marker of its own.
inductive ContextBody (value : List Char) : List Char → Prop where
  | raw : ContextBody value value
  | labelled (label : List Char) (sep : cut [] (label ++ ':' :: ' ' :: value) = some (label,value))
      (plain : ¬ "CIVMCP|".toList <:+: label) :
      ContextBody value (label ++ ':' :: ' ' :: value)

def Body (p : Packet) (value : List Char) : Prop :=
  ∃ s rest, Framed p s ∧ s.toList = 'O' :: rest ∧
    ContextBody value (rest.dropWhile (· == Char.ofNat 0))

theorem bodyOrigin (p : Packet) (tail : List Char)
    (h : Body p ("CIVMCP|".toList ++ tail)) :
    ∃ s, Clean p s ∧ textOf s = "CIVMCP|".toList ++ tail := by
  obtain ⟨s,rest,frame,eq,part⟩ := h
  refine ⟨s,⟨frame,?_⟩,?_⟩
  · rw [eq]
    intro bad
    obtain ⟨more,h⟩ := bad
    have absurd : ('E' : Char) = 'O' := (List.cons.inj h).1
    contradiction
  · simp only [textOf,eq]
    generalize rest.dropWhile (· == Char.ofNat 0) = body at *
    cases part with
    | raw => exact rawLabel tail
    | labelled label cutOk free => simp only [unlabel,cutOk,free,↓reduceIte]

theorem outFrame (t v : String) (p : Packet) (h : Body p (outTag t ++ v.toList)) :
    classifyPacket t p = ⟨false,false,true,v == "---END---",v⟩ := by
  unfold outTag at h
  simp only [String.toList_append,List.append_assoc] at h
  obtain ⟨s,clean,eq⟩ := bodyOrigin p _ h
  have good := packetExact p s |>.mpr clean.1
  have notErr := mt (List.isPrefixOf_iff_prefix.mp) clean.2
  have body : textOf s = outTag t ++ v.toList := by
    simpa only [outTag,String.toList_append,List.append_assoc] using eq
  have different : outTag t ++ v.toList ≠ endTag t := by
    unfold outTag endTag
    simp only [String.toList_append,List.append_assoc]
    intro bad
    have bad := List.append_cancel_left (List.append_cancel_left (show "CIVMCP|".toList ++ _ = "CIVMCP|".toList ++ _ from bad))
    have absurd : ('O' : Char) = 'E' := (List.cons.inj (List.cons.inj bad).2).1
    contradiction
  have out := List.isPrefixOf_iff_prefix.mpr (List.prefix_append (outTag t) v.toList)
  simp only [classifyPacket,good,notErr,tagMessage,body,beq_eq_false_iff_ne.mpr different,out]
  simp

theorem endFrame (t : String) (p : Packet) (h : Body p (endTag t)) :
    (classifyPacket t p).error = false ∧ (classifyPacket t p).done := by
  unfold endTag at h
  simp only [String.toList_append,List.append_assoc] at h
  obtain ⟨s,clean,eq⟩ := bodyOrigin p _ h
  exact ⟨(packetClean ..).mpr ⟨s,clean⟩,
    (packetDone ..).mpr ⟨s,clean,by simpa only [endTag,String.toList_append,List.append_assoc] using eq⟩⟩

-- Complete, dropped suffix, abort and unrelated traffic are distinct.
-- No program output is inferred from lack of an END.
inductive Channel (t : String) : List String → List Packet → Bool → Prop where
  | complete {p tail} : Body p (endTag t) → Channel t [] (p::tail) true
  | cut {todo} : Channel t todo [] false
  | failure {p todo tail} : (¬∃ s, Clean p s) → Channel t todo (p::tail) false
  | emit {p v todo ps done} : Body p (outTag t ++ v.toList) → Channel t todo ps done →
      Channel t (v::todo) (p::ps) done
  | other {p s todo ps done} : Clean p s → textOf s ≠ endTag t →
      (¬outTag t <+: textOf s) → Channel t todo ps done → Channel t todo (p::ps) done

theorem channelCollect (t : String) (vs : List String) (ps : List Packet) (done : Bool)
    (h : Channel t vs ps done) (acc : List String) :
    collect acc (ps.map (classifyPacket t)) =
      if done then some (acc ++ vs.filter (· != "---END---")) else none := by
  induction h generalizing acc with
  | complete h =>
    obtain ⟨no,yes⟩ := endFrame _ _ h
    simp [collect,no,yes]
  | cut => rfl
  | failure bad =>
    have err := mt (packetClean t _).mp bad
    simp at err
    simp [collect,err]
  | @emit p v todo ps done h _ ih =>
    rw [List.map_cons,collect,outFrame _ _ _ h]
    by_cases last : v = "---END---" <;> simp [last,ih,List.append_assoc]
  | @other p s todo ps done clean more foreign _ ih =>
    have good := (packetExact p s).mpr clean.1
    have notErr := mt (List.isPrefixOf_iff_prefix.mp) clean.2
    have notTag := mt (List.isPrefixOf_iff_prefix.mp) foreign
    rw [List.map_cons,collect]
    simp only [classifyPacket,good,notErr,↓reduceIte,tagMessage, beq_eq_false_iff_ne.mpr more,
      (Bool.not_eq_true _).mp notTag,Bool.false_and,Bool.false_eq_true]
    exact ih acc

theorem channelExact (t : String) (vs : List String) (ps : List Packet) (done : Bool)
    (h : Channel t vs ps done) :
    runPackets t ps = if done then some (vs.filter (· != "---END---")) else none := by
  simpa [runPackets] using channelCollect t vs ps done h []

end Runtime.Transport
