import sys
sys.path.insert(0, sys.argv[1])
import pipeline as p
for a, t in [("ASNYKA 25","BOLESŁAWIEC"),("WESOŁA 23A","X"),("1000-LECIA 32","X"),("KOSZUTY 16A","KOSZUTY"),("12","WOLA"),
             ("TARGOWA 2/4","X"),("WYSZYŃSKIEGO","X"),("DZIAŁKA NR 438/266","X"),("PLAC KOŚCIUSZKI 1","X"),("UL. J. ASNYKA 5 B","X"),
             ("AL. JANA PAWŁA II 12-14","X"),("3 MAJA","X"),("3-GO MAJA 7","X"),("AUTOSTRADA A4","X"),("GEN. WŁ. SIKORSKIEGO 3","X"),("GWARNA/MUZEALNA","X")]:
    print(a, "->", p.parse_adres(a, t))
for s in ["Aleja Jana Pawła II","Pawła II","3 Maja","generała Władysława Sikorskiego","Osiedle Tysiąclecia","Plac"]:
    print(s, p.street_variants(p.norm(s)))
for n in ["POLSKI KONCERN NAFTOWY ORLEN SPÓŁKA AKCYJNA NR 538","ŻMUDA SPÓŁKA JAWNA (PART. SHELL)","BP EUROPA SE","ANWIM SPÓŁKA AKCYJNA (MOYA)","STACJA LPG","MOLENDA JAN","UNIMOT SPOŁKA AKCYJNA (AVIA)"]:
    print(n, "->", repr(p.brand_of_nazwa(n)))
print(p.brands_in(p.norm("bp | BP | BP Europa SE")), p.brand_agrees("Lotos", ["Orlen"]), p.brand_agrees("Shell", ["BP"]), p.brand_agrees("", ["BP"]))
