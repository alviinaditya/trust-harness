// Small TextMate grammars for the two proof languages the docs show; Shiki ships neither.
const words = (list) => `\\b(?:${list.join('|')})\\b`;

export const dafny = {
	name: 'dafny',
	scopeName: 'source.dafny',
	patterns: [
		{ name: 'comment.line.double-slash.dafny', match: '//.*$' },
		{ name: 'comment.block.dafny', begin: '/\\*', end: '\\*/' },
		{ name: 'string.quoted.double.dafny', begin: '"', end: '"', patterns: [{ name: 'constant.character.escape.dafny', match: '\\\\.' }] },
		{ name: 'keyword.other.spec.dafny', match: words(['requires', 'ensures', 'invariant', 'decreases', 'modifies', 'reads', 'assert', 'assume', 'expect', 'old', 'fresh', 'forall', 'exists', 'calc']) },
		{ name: 'storage.type.declaration.dafny', match: words(['method', 'function', 'predicate', 'lemma', 'ghost', 'class', 'datatype', 'codatatype', 'module', 'import', 'trait', 'const', 'var', 'static', 'returns', 'type', 'newtype', 'constructor']) },
		{ name: 'keyword.control.dafny', match: words(['if', 'then', 'else', 'while', 'for', 'match', 'case', 'return', 'break', 'new', 'this']) },
		{ name: 'support.type.dafny', match: words(['int', 'nat', 'bool', 'real', 'char', 'string', 'seq', 'set', 'iset', 'map', 'imap', 'multiset', 'array', 'object']) },
		{ name: 'constant.language.dafny', match: words(['true', 'false', 'null']) },
		{ name: 'constant.numeric.dafny', match: '\\b\\d+(?:\\.\\d+)?\\b' },
		{ name: 'entity.name.function.dafny', match: '\\b[A-Za-z_][\\w\']*(?=\\s*\\()' },
		{ name: 'keyword.operator.dafny', match: ':=|==>|<==>|<==|&&|\\|\\||==|!=|<=|>=|[<>+\\-*/%!]' },
	],
};

export const tla = {
	name: 'tla',
	aliases: ['tlaplus'],
	scopeName: 'source.tla',
	patterns: [
		{ name: 'comment.line.tla', match: '\\\\\\*.*$' },
		{ name: 'comment.block.tla', begin: '\\(\\*', end: '\\*\\)' },
		{ name: 'comment.line.module-rule.tla', match: '^\\s*(?:-{4,}|={4,}).*$' },
		{ name: 'string.quoted.double.tla', begin: '"', end: '"' },
		{ name: 'keyword.other.tla', match: words(['MODULE', 'EXTENDS', 'VARIABLE', 'VARIABLES', 'CONSTANT', 'CONSTANTS', 'ASSUME', 'THEOREM', 'INSTANCE', 'WITH', 'LOCAL', 'RECURSIVE', 'INIT', 'NEXT', 'INVARIANT', 'INVARIANTS', 'PROPERTY', 'PROPERTIES', 'SPECIFICATION', 'CHECK_DEADLOCK']) },
		{ name: 'keyword.control.tla', match: words(['LET', 'IN', 'IF', 'THEN', 'ELSE', 'CASE', 'OTHER', 'CHOOSE', 'EXCEPT', 'DOMAIN', 'SUBSET', 'UNION', 'ENABLED', 'UNCHANGED', 'LAMBDA']) },
		{ name: 'constant.language.tla', match: words(['TRUE', 'FALSE', 'BOOLEAN', 'Nat', 'Int', 'Seq']) },
		{ name: 'constant.numeric.tla', match: '\\b\\d+\\b' },
		{ name: 'keyword.operator.tla', match: '/\\\\|\\\\/|\\\\(?:in|notin|A|E|subseteq|cup|cap|o|X)\\b|==|=>|<=>|\\[\\]|<>|~>|\\.\\.|\\|->|->|\'|#|<=|>=|[=<>+\\-~]' },
		{ name: 'entity.name.function.tla', match: '^[A-Z][\\w]*(?=\\s*(?:\\([^)]*\\))?\\s*==)' },
	],
};
