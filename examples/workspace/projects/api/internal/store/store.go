// Package store holds every note in memory. No other package keeps notes.
package store

import (
	"strings"
	"sync"
)

// Note is a single stored note.
type Note struct {
	ID   int    `json:"id"`
	Text string `json:"text"`
}

// Store is a concurrency-safe in-memory note collection.
type Store struct {
	mu    sync.Mutex
	notes []Note
}

// New returns an empty Store.
func New() *Store {
	return &Store{}
}

// List returns a copy of all notes in insertion order.
func (s *Store) List() []Note {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]Note{}, s.notes...)
}

// Add stores a new note and returns it with its assigned id.
func (s *Store) Add(text string) Note {
	s.mu.Lock()
	defer s.mu.Unlock()
	n := Note{ID: len(s.notes) + 1, Text: text}
	s.notes = append(s.notes, n)
	return n
}

// Find returns the notes whose text contains word, ignoring case.
func (s *Store) Find(word string) []Note {
	s.mu.Lock()
	defer s.mu.Unlock()
	needle := strings.ToLower(word)
	found := []Note{}
	for _, n := range s.notes {
		if strings.Contains(strings.ToLower(n.Text), needle) {
			found = append(found, n)
		}
	}
	return found
}
