package auth

import "testing"

func TestPasswordHash(t *testing.T) {
	h, err := HashPassword("correct horse")
	if err != nil {
		t.Fatal(err)
	}
	h2, _ := HashPassword("correct horse")
	if h == h2 {
		t.Error("two hashes of one password must differ (salt)")
	}
	if ok, err := VerifyPassword("correct horse", h); err != nil || !ok {
		t.Errorf("right password: %v %v", ok, err)
	}
	if ok, _ := VerifyPassword("wrong", h); ok {
		t.Error("wrong password accepted")
	}
	for _, bad := range []string{"", "x", "$argon2id$v=19$m=1$x$y", "$argon2i$v=19$m=65536,t=3,p=2$aaaa$aaaa",
		"$argon2id$v=19$m=65536,t=3,p=2$aaaa$", "$argon2id$v=19$m=65536,t=0,p=2$aaaa$aaaa"} {
		if ok, err := VerifyPassword("x", bad); ok || err == nil {
			t.Errorf("%q: malformed hash accepted", bad)
		}
	}
}
