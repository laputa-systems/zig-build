; expect: rejected
; property: read after free
declare noalias ptr @malloc(i64)
declare void @free(ptr)
define i64 @direct_uaf() {
entry:
  %p = call noalias ptr @malloc(i64 8)
  call void @free(ptr %p)
  %v = load i64, ptr %p
  ret i64 %v
}
