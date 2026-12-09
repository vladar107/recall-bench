PILOT := submissions/pilot-m0.json
V2 := submissions/76e5ed2a991d.json submissions/88644446d28c.json submissions/88e4e3364e80.json submissions/f30508862c36.json
SUBS := $(PILOT) $(V2)
INPUTS := $(foreach f,$(SUBS),--input $(f))
TEX_BUILD := build

.PHONY: all results pdf audit test clean

all: results pdf

results: results/machines.json results/pooled.json

results/machines.json: paper/analysis.py $(SUBS)
	@mkdir -p results
	osaudit run $(INPUTS) -o $@ -- python3 paper/analysis.py machines $(SUBS)

results/pooled.json: paper/analysis.py $(SUBS)
	@mkdir -p results
	osaudit run $(INPUTS) -o $@ -- python3 paper/analysis.py pooled $(SUBS)

pdf: paper/main.pdf

paper/main.pdf: paper/main.tex paper/arxiv.sty
	@mkdir -p paper/$(TEX_BUILD)
	cd paper && pdflatex -interaction=nonstopmode -halt-on-error -output-directory=$(TEX_BUILD) main.tex
	cd paper && pdflatex -interaction=nonstopmode -halt-on-error -output-directory=$(TEX_BUILD) main.tex
	cp paper/$(TEX_BUILD)/main.pdf $@

audit:
	osaudit

test:
	python3 -m unittest test_bench
	cd paper && python3 -m unittest test_analysis

clean:
	rm -rf paper/$(TEX_BUILD)
