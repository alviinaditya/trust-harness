package store

import "testing"

func TestAddAssignsSequentialIDs(t *testing.T) {
	s := New()
	a := s.Add("first")
	b := s.Add("second")
	if a.ID != 1 || b.ID != 2 {
		t.Fatalf("ids = %d, %d; want 1, 2", a.ID, b.ID)
	}
}

func TestListEmptyIsNonNil(t *testing.T) {
	if got := New().List(); got == nil || len(got) != 0 {
		t.Fatalf("List() = %#v; want empty non-nil slice", got)
	}
}

func TestListReturnsCopy(t *testing.T) {
	s := New()
	s.Add("x")
	s.List()[0].Text = "changed"
	if got := s.List()[0].Text; got != "x" {
		t.Fatalf("text = %q; want x", got)
	}
}

func TestFindIgnoresCase(t *testing.T) {
	s := New()
	s.Add("Buy Milk")
	s.Add("walk dog")
	got := s.Find("MILK")
	if len(got) != 1 || got[0].Text != "Buy Milk" {
		t.Fatalf("Find = %#v", got)
	}
	if none := s.Find("zzz"); none == nil || len(none) != 0 {
		t.Fatalf("Find(zzz) = %#v; want empty non-nil slice", none)
	}
}
