import KnowledgeReads

namespace Runtime.Knowledge

def Topic (q : Search) (c : Card) := q.topic = none ∨ q.topic = some c.topic

def NameHit (q : Search) (c : Card) := ∃ s,
  (s = c.id ∨ s ∈ c.names ∨ ∃ names ∈ c.aliases, s ∈ names) ∧ (q.foldCase s).contains q.needle

theorem knowledgeLiteral (q : Search) (c : Card) :
    literal q c ↔ Topic q c ∧ NameHit q c := by
  simp [literal,inTopic,Topic,NameHit,labels]
  grind

def Match (q : Search) (cards : List Card) (c : Card) :=
  c ∈ cards ∧ Topic q c ∧ (NameHit q c ∨
    (q.needle = "科研同盟" ∧ c.id = "ALLIANCE_RESEARCH" ∧
      ¬∃ x ∈ cards, Topic q x ∧ NameHit q x))

theorem knowledgeMatches (q : Search) (cards : List Card) (c : Card) :
    c ∈ candidates q cards ↔ Match q cards c := by
  simp only [candidates,Match]
  split <;> rename_i cond <;>
    simp only [Bool.and_eq_true, beq_iff_eq, List.isEmpty_iff,
      List.filter_eq_nil_iff, knowledgeLiteral] at cond <;>
    simp only [List.mem_filter,knowledgeLiteral,Bool.and_eq_true,beq_iff_eq]
  · have topic : inTopic q c ↔ Topic q c := by simp [inTopic,Topic]
    grind
  · grind

theorem rankedMatches (q : Search) (cards : List Card) :
    (ranked q cards).Perm (candidates q cards) :=
  List.filter_append_perm ..

theorem knowledgePage (q : Search) (cards : List Card) (limit : Nat) :
    let out := page q cards limit
    out.1 = (candidates q cards).length ∧
    (out.2.1 ↔ limit < out.1) ∧
    out.2.2.length = min limit out.1 ∧
    (∀ row ∈ out.2.2, ∃ c, Match q cards c ∧ summary c = row) ∧
    (out.1 ≤ limit → ∀ c, Match q cards c → summary c ∈ out.2.2) := by
  have perm := rankedMatches q cards
  simp only [page,List.length_map,List.length_take,decide_eq_true_eq]
  refine ⟨perm.length_eq,trivial,trivial,?_,?_⟩
  · intro row h
    obtain ⟨c,mem,eq⟩ := List.mem_map.mp h
    exact ⟨c,(knowledgeMatches ..).mp (perm.mem_iff.mp (List.mem_of_mem_take mem)),eq⟩
  · intro bound c valid
    rw [List.take_of_length_le bound]
    exact List.mem_map.mpr ⟨c,perm.mem_iff.mpr ((knowledgeMatches ..).mpr valid),rfl⟩

def Current (e : Evidence) :=
  e.bundled ∧ e.reviewed ∧ e.initial ∧ e.files ∧ e.finalManifest

theorem externalExact (e : Evidence) (child expected : Option String) (published : String) :
    verify e child expected = some published ↔ Current e ∧
      child = some published ∧ expected = some published := by
  cases child <;> cases expected <;>
    simp [verify,Current,guard,Option.bind_eq_some_iff] <;> grind

theorem externalMismatch (e : Evidence) (child expected : Option String)
    (wrong : child ≠ expected) : verify e child expected = none := by
  cases eq : verify e child expected with
  | none => rfl
  | some published =>
    obtain ⟨_,c,s⟩ := (externalExact ..).mp eq
    exact False.elim (wrong (c.trans s.symm))

theorem externalPage (q : Search) (cards : List Card) (limit : Nat)
    (encode : Nat × Bool × List (String × String × List String × String) → String)
    (e : Evidence) (child : Option String) (published : String)
    (ok : verify e child (some (encode (page q cards limit))) = some published) :
    Current e ∧ child = some published ∧
      ∃ total truncated rows, published = encode (total,truncated,rows) ∧
        total = (candidates q cards).length ∧ (truncated ↔ limit < total) ∧
        rows.length = min limit total ∧
        (∀ row ∈ rows, ∃ c, Match q cards c ∧ summary c = row) ∧
        (total ≤ limit → ∀ c, Match q cards c → summary c ∈ rows) := by
  obtain ⟨valid,observed,eq⟩ := (externalExact ..).mp ok
  let result := page q cards limit
  exact ⟨valid,observed,result.1,result.2.1,result.2.2,
         (Option.some.inj eq).symm,knowledgePage ..⟩

end Runtime.Knowledge
