import Language
namespace Runtime.Transport
-- Lexical predicates on one decoded frame, relative to the current token.
structure Msg where
  error : Bool
  done : Bool
  output : Bool
  sentinel : Bool
  value : String

def collect (acc : List String) : List Msg → Option (List String)
  | [] => none
  | f :: rest =>
    if f.error then none else
    if f.done then some acc else
    if f.output && !f.sentinel then collect (acc ++ [f.value]) rest else collect acc rest
end Runtime.Transport
