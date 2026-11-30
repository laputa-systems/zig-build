; expect: rejected
; property: visible helper invalidates caller allocation
declare noalias ptr @malloc(i64)
declare void @free(ptr)
define void @dispose(ptr %p) {
entry:
  call void @free(ptr %p)
  ret void
}
define i64 @helper_free() {
entry:
  %p = call noalias ptr @malloc(i64 8)
  call void @dispose(ptr %p)
  %v = load i64, ptr %p
  call void @free(ptr %p)
  ret i64 %v
}
