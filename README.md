![Screenshot Title](F00_ide.png)

# F00 CPU Project

**Support LenaOS Team:** [Ko-fi — one-off £1](https://ko-fi.com/lenaosteam) · [Patreon — £5, £15 or £100 a month](https://www.patreon.com/c/LenaOSTeam)

A complete development environment and implementation for the F00 16-bit embedded CPU, originally designed by Jeff Davies in 1999 — web IDE, VHDL CPU, DOS and software library, and a full FPGA system for the Tang Nano 9K.
[try IDE](https://raw.githack.com/hipparchus2000/f00/master/F00-CPU-Project/web-ide/f00-web-ide.html)

## 🚀 Quick Start

### Web IDE (Recommended)
1. **Open** `F00-CPU-Project/web-ide/f00-web-ide.html` in any modern web browser
2. **Load an example** by clicking the "Example" button
3. **Assemble** the code with Ctrl+B or the "Assemble" button
4. **Run** the program with Ctrl+R or the "Run" button
5. **Watch output** in the UART terminal window

### Example Programs
Try these sample programs in the `F00-CPU-Project/examples/` folder:
- `hello-world.f00` - Basic UART output
- `arithmetic-test.f00` - Tests all arithmetic operations
- `memory-test.f00` - Memory read/write verification
- `fibonacci.f00` - Fibonacci sequence generator

### Program library and DOS
`F00-CPU-Project/programs/` holds a full software library: a
COMMAND-style DOS with subdirectories, PATH, batch files, history
and tab completion, plus BASIC, FORTH, ELIZA, a nano-style editor,
vi, a SuperCalc-style spreadsheet, WordPro, adventure and Trek
games, Galaxian/Pac-Man-style arcade games, the Kip and June
bitmap platformers, music, and Unix-style utilities (grep, sort,
wc, hex, disassembler). Sources, assembled images, manifest with
exact expected outputs:
`python3 F00-CPU-Project/tools/build_programs.py`. Instruction test
suite (every opcode, flags, branches, traps, MMU, protection) in
`F00-CPU-Project/tests/instruction/`; memory map and Tang Nano 9K
boot sequence in `F00-CPU-Project/documentation/MEMORY-MAP.md`,
DOS/console contract in `F00-CPU-Project/documentation/DOS.md`.

### Tang Nano 9K FPGA
The F00 runs on FPGA hardware: a complete VHDL system for the
Sipeed Tang Nano 9K (Gowin GW1NR-9C) — CPU + unified RAM + SD/TF
storage + UART + HDMI text/bitmap console with AY sound over HDMI
audio + PS/2 keyboard, DOS booting from a raw FAT16 TF card
straight to an `A:\>` prompt (the banked PSRAM window is stubbed
in the current trial top).

**Status, 24 December 2026: timing closed, released at 9 MHz.**
Gowin place-and-route passes on the GW1NR-9 with the CPU clock
divided by three to 9 MHz: CLK27 Fmax 27.222 MHz against the
27 MHz constraint, CPUCLK Fmax 11.290 MHz against 9 MHz, setup
and hold TNS 0.000 with zero violated endpoints. Logic
7,600/8,640 (88%), BSRAM 26/26. The timing-closed bitstream
(3,558,476 bytes) and a FAT16 DOS card image are packaged with
programming, SD-writing and PS/2 wiring instructions (clock pin
25, data pin 26, level-shifted — never pull up to 5 V into the
FPGA). All 12 GHDL testbenches pass, including DOS boot from an
image-backed SD model. Nothing has been programmed yet: the
Tang Nano 9K board was still in transit, so first run on real
hardware is the next step. Running the CPU at the full 27 MHz
is future timing work. Start with
[`F00-CPU-Project/vhdl-implementation/tang/README.md`](F00-CPU-Project/vhdl-implementation/tang/README.md)
(architecture, pin sources, Gowin build steps) and
[`F00-CPU-Project/documentation/TANG-BRINGUP.md`](F00-CPU-Project/documentation/TANG-BRINGUP.md)
(staged board bring-up checklist).

## 📁 Project Structure

```
F00-CPU-Project/
├── README.md                  # This file
├── licence.htm               # Original OpenIP hardware licence (see root LICENSE)
├── web-ide/                  # Complete web-based development environment
│   ├── f00-web-ide.html     # Single-file IDE (assembler + simulator)
│   └── README.md            # Web IDE documentation
├── examples/                 # Sample F00 assembly programs
│   ├── arithmetic-test.f00  # Arithmetic operations test
│   ├── fibonacci.f00        # Fibonacci sequence
│   └── memory-test.f00      # Memory operations test
├── documentation/            # Technical documentation
│   ├── F00-CPU-Programmers-Reference.md  # Complete ISA reference
│   └── ...                  # Additional docs
├── tools/                    # Golden ISA model + web IDE tests
├── vhdl-implementation/      # Complete VHDL CPU + verification
└── archive/                  # Historical/reference files
    ├── original-abel/        # Original Abel HDL source
    ├── original-c-tools/     # Original C assembler/simulator
    ├── vhdl-translation/     # Abel-to-VHDL translation
    ├── original-documentation/  # Original design docs
    └── original-archive/     # Jeff Davies' original files
```

## 🎯 F00 CPU Overview

The F00 is a **16-bit Harvard-port** embedded CPU (the current
SoC maps instruction and data ports onto one unified memory, so
loaded programs execute — see `documentation/MEMORY-MAP.md`)
designed for:
- **FPGA implementation** (portable VHDL, block-RAM friendly)
- **Real-time applications** (no virtual memory overhead)
- **Educational use** (clean, simple instruction set)
- **Embedded systems** (multimedia, consumer electronics)

### Key Features
- **32 general-purpose registers** (R0-R31)
- **64K-word unified address space** (Harvard ports, one memory;
  16K words of BSRAM on the Tang Nano 9K + banked PSRAM window)
- **Memory-mapped I/O** with virtual UART
- **Supervisor/user modes** with MMU support
- **Interrupt handling** and system calls
- **RISC-like instruction set** with 16-bit fixed-width instructions

## 🔧 Development Workflow

### 1. Write Assembly Code
```assembly
; Hello World in F00 Assembly
CODEORG 0

START:  LOADIMM R0,32767    ; UART address
        LOADIMM R1,72       ; 'H'
        STORE R1,R0         ; Print character
        ; ... continue with more characters
        JUMPRIMM START      ; Loop
```

### 2. Use the Web IDE
- **Syntax highlighting** with line numbers
- **Real-time assembly** with error reporting
- **Step-by-step debugging** with register monitoring
- **Memory visualization** (ROM, RAM, hex dump)
- **UART I/O terminal** for program interaction

### 3. Test and Debug
- **Single-step execution** to trace program flow
- **Register monitoring** with change highlighting
- **Memory inspection** in multiple formats
- **Symbol table** for label/address lookup

## 📚 Documentation

### For Programmers
- **[F00 CPU Programmer's Reference](F00-CPU-Project/documentation/F00-CPU-Programmers-Reference.md)** - Complete instruction set and architecture guide
- **[Web IDE User Guide](F00-CPU-Project/web-ide/README.md)** - How to use the development environment

### For Hardware Engineers  
- **[VHDL Implementation](F00-CPU-Project/vhdl-implementation/)** - Complete CPU in portable VHDL (ISM sequencer + datapath/ALU/register file/MMU), GHDL-verified against a golden model; runs the example programs
- **[Tang Nano 9K FPGA](F00-CPU-Project/vhdl-implementation/tang/README.md)** - Board top level, pin constraints with sources, Gowin build and programming scripts (`build_gowin.tcl`, `program.sh`), and the [bring-up checklist](F00-CPU-Project/documentation/TANG-BRINGUP.md)

## 🎮 Instruction Set Highlights

### Data Movement
- `MOVE Ra,Rb` - Copy register to register
- `LOAD Ra,Rb` - Load from memory address in Ra
- `STORE Ra,Rb` - Store to memory address in Rb
- `LOADIMM Ra,#imm` - Load 16-bit immediate value

### Arithmetic & Logic
- `ADD Ra,Rb` - Add with carry/zero flags
- `SUB Ra,Rb` - Subtract with flags
- `AND/OR/NOT Ra,Rb` - Bitwise operations
- `SHIFTL/SHIFTR Ra,Rb` - Single-bit shifts

### Control Flow
- `JUMPABS Ra` - Jump to address in register
- `JUMPRIMM #offset` - Relative jump (-512 to +511)
- `JUMPRIMMC/JUMPRIMMZ` - Conditional jumps (carry/zero)
- `SYSCALL` - System call (supervisor mode)

## 💻 System Requirements

### Web IDE
- **Any modern browser** (Chrome, Firefox, Safari, Edge)
- **No installation required** - runs entirely in browser
- **Offline capable** - no internet connection needed
- **Works on tablets** - responsive design

### Historical Tools (Archive)
- **Xilinx Foundation** (for original Abel/VHDL)
- **GCC** (for original C assembler/simulator)
- **Linux/Windows** (original development environment)

## 🤝 Contributing

This is an educational and historical preservation project. Contributions welcome:

1. **Bug reports** for the web IDE or simulator
2. **Example programs** demonstrating F00 capabilities  
3. **Documentation improvements** and tutorials
4. **Tool enhancements** (debugger features, optimizations)

## 📜 License & Credits

### Original F00 Design
- **Designer**: Jeff Davies (1999)
- **License**: GNU Public License (see `licence.htm`)
- **Website**: Originally hosted at jeff@llandre.freeserve.co.uk

### Modern Implementation  
- **Web IDE**: JavaScript translation of original C tools
- **VHDL Translation**: Modernized HDL implementation
- **Documentation**: Comprehensive programmer's reference
- **Examples**: Educational assembly programs

## 🌟 Legacy

The F00 CPU represents an important milestone in open-source processor design, predating many modern RISC-V and open hardware initiatives. This project preserves Jeff Davies' pioneering work while making it accessible to modern developers and students.

**Ready to start programming?** Open `F00-CPU-Project/web-ide/f00-web-ide.html` and begin your F00 CPU journey!

---

*"The F00 CPU - Where embedded processing meets educational excellence"*
