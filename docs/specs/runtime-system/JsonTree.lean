import JsonText

namespace Runtime.Json
open Runtime.Data Runtime.Ingress Runtime.Bridge

-- Reduction state. A comma moves to a nonempty production, so neither
-- trailing commas nor an object key without a colon can close a frame.
inductive Context where
  | root
  | arr (rev : List Value) (outer : Context)
  | obj (rev : List (String × Value)) (key : String) (outer : Context)

inductive State where
  | value (k : Context)
  | first (k : Context)
  | key (rev : List (String × Value)) (k : Context)
  | openObj (k : Context)
  | colon (k : Context)
  | after (v : Value) (k : Context)

def beginValue (k : Context) : Token → Option State
  | .atom v => some (.after v k)
  | .left => some (.first k)
  | .start => some (.openObj k)
  | _ => none

def shift : State → Token → Option State
  | .value k, t => beginValue k t
  | .first k, .right => some (.after (.array []) k)
  | .first k, t => beginValue (.arr [] k) t
  | .openObj k, .stop => some (.after (.object []) k)
  | .openObj k, .atom (.text s) => some (.colon (.obj [] s k))
  | .key fs k, .atom (.text s) => some (.colon (.obj fs s k))
  | .colon k, .colon => some (.value k)
  | .after v (.arr xs k), .comma => some (.value (.arr (v :: xs) k))
  | .after v (.arr xs k), .right => some (.after (.array (v :: xs).reverse) k)
  | .after v (.obj fs s k), .comma => some (.key ((s,v) :: fs) k)
  | .after v (.obj fs s k), .stop => some (.after (.object ((s,v) :: fs).reverse) k)
  | _, _ => none

-- Token grammar with a suffix. The three families of productions return
-- a value, all remaining array items or all remaining object fields.
inductive Goal where
  | value | array (x : Value) (xs : List Value)
  | object (s : String) (v : Value) (fs : List (String × Value))

inductive Derive : Goal → List Token → Value → List Token → Prop where
  | atom (v rest) : Derive .value (.atom v :: rest) v rest
  | emptyArray (rest) : Derive .value (.left :: .right :: rest) (.array []) rest
  | emptyObject (rest) : Derive .value (.start :: .stop :: rest) (.object []) rest
  | array {ts x mid v rest} : Derive .value ts x mid → Derive (.array x []) mid v rest →
      Derive .value (.left :: ts) v rest
  | object {ts s x mid v rest} : Derive .value ts x mid → Derive (.object s x []) mid v rest →
      Derive .value (.start :: .atom (.text s) :: .colon :: ts) v rest
  | endArray (x xs rest) : Derive (.array x xs) (.right :: rest) (.array (xs ++ [x])) rest
  | endObject (s x fs rest) : Derive (.object s x fs) (.stop :: rest) (.object (fs ++ [(s,x)])) rest
  | item {x xs ts y mid v rest} : Derive .value ts y mid → Derive (.array y (xs ++ [x])) mid v rest →
      Derive (.array x xs) (.comma :: ts) v rest
  | field {s x fs key ts y mid v rest} : Derive .value ts y mid →
      Derive (.object key y (fs ++ [(s,x)])) mid v rest →
      Derive (.object s x fs) (.comma :: .atom (.text key) :: .colon :: ts) v rest

def startAt (k : Context) : Goal → State
  | .value => .value k
  | .array x xs => .after x (.arr xs.reverse k)
  | .object s x fs => .after x (.obj fs.reverse s k)

def drive (st : State) (ts : List Token) := ts.foldlM shift st

theorem arrayFirst (xs : List Token) (v : Value) (rest : List Token)
    (h : Derive .value xs v rest) (k : Context) :
    drive (.first k) xs = drive (.value (.arr [] k)) xs := by
  cases h <;> rfl

theorem grammarRuns {g : Goal} {ts rest : List Token} {v : Value}
    (h : Derive g ts v rest) (k : Context) :
    drive (startAt k g) ts = drive (.after v k) rest := by
  induction h generalizing k with
  | atom | emptyArray | emptyObject => rfl
  | endArray | endObject => simp [startAt,drive,List.reverse_cons,shift]
  | array a _ ih tail =>
    change drive (.first k) _ = _
    rw [arrayFirst _ _ _ a,show State.value (.arr [] k) = startAt (.arr [] k) .value from rfl,ih]
    exact tail k
  | @object ts s x mid v rest _ _ ih tail =>
    change drive (startAt (.obj [] s k) .value) _ = _
    rw [ih]
    exact tail k
  | @item x xs ts y mid v rest _ _ ih tail =>
    change drive (startAt (.arr (x :: xs.reverse) k) .value) _ = _
    rw [ih]
    simpa [startAt] using tail k
  | @field s x fs key ts y mid v rest _ _ ih tail =>
    change drive (startAt (.obj ((s,x) :: fs.reverse) key k) .value) _ = _
    rw [ih]
    simpa [startAt] using tail k

def Done (out : Value) : Context → Value → List Token → Prop
  | .root, v, ts => v = out ∧ ts = []
  | .arr xs k, v, ts => ∃ w r, Derive (.array v xs.reverse) ts w r ∧ Done out k w r
  | .obj fs s k, v, ts => ∃ w r, Derive (.object s v fs.reverse) ts w r ∧ Done out k w r

def Read (out : Value) (k : Context) (ts : List Token) :=
  ∃ x r, Derive .value ts x r ∧ Done out k x r

def Fields (out : Value) (k : Context) (fs : List (String × Value)) (ts : List Token) :=
  ∃ s rest, ts = .atom (.text s) :: .colon :: rest ∧ Read out (.obj fs s k) rest

def Accept (out : Value) : State → List Token → Prop
  | .value k, ts => Read out k ts
  | .first k, ts => (∃ r, ts = .right :: r ∧ Done out k (.array []) r) ∨ Read out (.arr [] k) ts
  | .openObj k, ts => (∃ r, ts = .stop :: r ∧ Done out k (.object []) r) ∨ Fields out k [] ts
  | .key fs k, ts => Fields out k fs ts
  | .colon k, ts => ∃ r, ts = .colon :: r ∧ Read out k r
  | .after v k, ts => Done out k v ts

theorem beginBack (k : Context) (t : Token) (s : State) (ts : List Token) (out : Value)
    (h : beginValue k t = some s) (p : Accept out s ts) : Read out k (t :: ts) := by
  cases t <;> cases h
  · exact ⟨_,_,.atom _ _,p⟩
  · rcases p with ⟨r,rfl,d⟩ | ⟨x,m,a,w,r,b,d⟩
    · exact ⟨_,_,.emptyArray _,d⟩
    · exact ⟨_,_,.array a b,d⟩
  · rcases p with ⟨r,rfl,d⟩ | ⟨key,rest,rfl,x,m,a,w,r,b,d⟩
    · exact ⟨_,_,.emptyObject _,d⟩
    · exact ⟨_,_,.object a b,d⟩

theorem shiftBack (st : State) (t : Token) (s : State) (ts : List Token) (out : Value)
    (h : shift st t = some s) (p : Accept out s ts) : Accept out st (t :: ts) := by
  cases st with
  | value k => exact beginBack k t s ts out h p
  | first k =>
    cases t with
    | right => cases h; exact .inl ⟨_,rfl,p⟩
    | _ => exact .inr (beginBack _ _ _ _ _ h p)
  | openObj k =>
    cases t with
    | atom v =>
      cases v <;> cases h
      obtain ⟨_,rfl,r⟩ := p
      exact .inr ⟨_,_,rfl,r⟩
    | stop => cases h; exact .inl ⟨_,rfl,p⟩
    | _ => contradiction
  | key fs k =>
    cases t with
    | atom v =>
      cases v <;> cases h
      obtain ⟨_,rfl,r⟩ := p
      exact ⟨_,_,rfl,r⟩
    | _ => contradiction
  | colon k => cases t <;> cases h; exact ⟨_,rfl,p⟩
  | after x k =>
    cases k with
    | root => cases t <;> contradiction
    | arr xs k =>
      cases t <;> cases h
      · exact ⟨_,_,.endArray _ _ _,by simpa [Accept] using p⟩
      · obtain ⟨y,m,a,w,r,b,d⟩ := p
        exact ⟨_,_,.item a (by simpa using b),d⟩
    | obj fs key k =>
      cases t <;> cases h
      · exact ⟨_,_,.endObject _ _ _ _,by simpa [Accept] using p⟩
      · obtain ⟨_,_,rfl,y,m,a,w,r,b,d⟩ := p
        exact ⟨_,_,.field a (by simpa using b),d⟩

theorem driveBack (st : State) (ts : List Token) (v : Value)
    (h : drive st ts = some (.after v .root)) : Accept v st ts := by
  induction ts generalizing st with
  | nil => cases h; exact ⟨rfl,rfl⟩
  | cons t ts ih =>
    simp only [drive,List.foldlM_cons,Bind.bind,Option.bind_eq_some_iff] at h
    obtain ⟨s,a,b⟩ := h
    exact shiftBack _ _ _ _ _ a (ih _ b)

def finish : State → Option Value
  | .after v .root => some v
  | _ => none

def decodeText (limit : Nat) (s : String) : Option Value := do
  let ts ← scan limit s.toList.length s.toList
  finish (← drive (.value .root) ts)

def Document (limit : Nat) (s : String) (v : Value) :=
  ∃ ts, Tokens limit s.toList ts ∧ Derive .value ts v []

theorem documentExact (limit : Nat) (s : String) (v : Value) :
    decodeText limit s = some v ↔ Document limit s v := by
  simp only [decodeText,Bind.bind,Option.bind_eq_some_iff,tokensExact _ _ _ _ (Nat.le_refl _),Document]
  constructor
  · rintro ⟨ts,toks,st,h,f⟩
    have eq : st = .after v .root := by
      unfold finish at f; split at f <;> cases f; rfl
    subst st
    obtain ⟨x,r,p,rfl,rfl⟩ := driveBack _ _ _ h
    exact ⟨ts,toks,p⟩
  · rintro ⟨ts,toks,p⟩
    exact ⟨ts,toks,_,grammarRuns p .root,rfl⟩

def codec (limit : Nat) (sdk : String → Option View) : Codec := ⟨decodeText limit,sdk⟩

theorem textToTool (limit : Nat) (sdk : String → Option View) (raw : ByteArray) (v : Value) :
    dispatch (codec limit sdk) raw = some v ↔
      ∃ s, raw.data.toList.getLast? = some 10 ∧ s.toUTF8 = raw ∧ Document limit s v ∧
        Everywhere v ∧ Envelope v ∧ sdk s = some (original v) := by
  simp only [frameOrigin,Origin,codec,documentExact]

end Runtime.Json
