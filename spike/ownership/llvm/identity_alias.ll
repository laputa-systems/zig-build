; expect: rejected
; property: returned alias becomes invalid after free
declare noalias ptr @malloc(i64)
declare void @free(ptr)
define ptr @identity(ptr %p) {
entry:
  ret ptr %p
}
define i64 @identity_alias() {
entry:
  %p = call noalias ptr @malloc(i64 8)
  %q = call ptr @identity(ptr %p)
  call void @free(ptr %p)
  %v = load i64, ptr %q
  ret i64 %v
}
