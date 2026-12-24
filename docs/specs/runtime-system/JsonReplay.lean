import JsonTree
open Runtime.Data Runtime.Json Runtime.Ingress

-- The test channel is a list of Unicode scalar numbers. It must not use
-- either JSON parser to frame inputs or to compare their outputs.
def codepoints (s : String) := String.intercalate "," (s.toList.map fun c => toString c.toNat)

mutual
  def represent : Value → String
    | .null => "n"
    | .flag b => if b then "t" else "f"
    | .integer n => "i" ++ toString n
    | .floating b => "d" ++ toString b.toNat
    | .text s => "s(" ++ codepoints s ++ ")"
    | .array xs => "[" ++ items xs ++ "]"
    | .object fs => "{" ++ fields fs ++ "}"
  def items : List Value → String
    | [] => ""
    | x :: xs => represent x ++ ";" ++ items xs
  def fields : List (String × Value) → String
    | [] => ""
    | (k,x) :: fs => codepoints k ++ ":" ++ represent x ++ ";" ++ fields fs
end

def main (args : List String) : IO Unit := do
  let [cap] := args | throw (.userError "expected integer length limit")
  let stdin ← IO.getStdin
  repeat
    let line ← stdin.getLine
    if line.isEmpty then break
    let s := String.ofList ((line.trimAscii.toString.splitOn ",").filterMap fun c => c.toNat?.map Char.ofNat)
    match parse (decodeText cap.toNat! s) with
    | some v => IO.println (represent v)
    | none => IO.println "-"
