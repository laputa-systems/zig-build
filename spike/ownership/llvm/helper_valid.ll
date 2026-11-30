; expect: accepted
; property: none
declare noalias ptr @malloc(i64)
declare void @free(ptr)
define void @dispose(ptr %p) {
entry:
  call void @free(ptr %p)
  ret void
}
define void @helper_valid() {
entry:
  %p = call noalias ptr @malloc(i64 8)
  call void @dispose(ptr %p)
  ret void
}
