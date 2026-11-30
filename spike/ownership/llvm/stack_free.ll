; expect: rejected
; property: free requires a heap allocation
declare void @free(ptr)
define void @stack_free() {
entry:
  %p = alloca i64
  call void @free(ptr %p)
  ret void
}
