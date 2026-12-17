"""Local pipeline logging; shared logger instance is imported by helper.py."""
from datetime import datetime
# ============================================================================
# 2. Local logging
# ============================================================================

# Module declaration
#-----------------------------------------------------------#
import os
#-----------------------------------------------------------#

global path
path = '.'


class Logger:

    """
    This is logger class
    """
    global filename 
    filename = f"/log_file.txt"

    def create_log_file(self):
        try:
            log_filepath = os.path.join(path, filename.lstrip('/'))
            with open(log_filepath, "w", encoding="utf-8") as file:
                file.write("\n")
                space = 30
                file.write("\n" + " "*space + "|¯¯|       |¯¯¯¯¯¯¯¯|  |¯¯¯¯¯¯¯|  |¯¯¯¯¯¯|")
                file.write("\n" + " "*space + "|  |       |  |¯¯|  |  |  |¯¯¯¯   |  |¯¯¯ ")
                file.write("\n" + " "*space + "|  |       |  |  |  |  |  | |¯¯|  |___¯¯¯|")
                file.write("\n" + " "*space + "|  |____   |  |__|  |  |  |_|  |   ___|  |")
                file.write("\n" + " "*space + "|_______|  |________|  |_______|  |______|")
                file.write("\n\n")
                file.write("=="*75 + "\n")
                file.write("              DATETIME           | TYPE |                                    MESSAGE                                    | AI REMARKS\n")
                file.write("=="*75 + "\n")
        except Exception as e:
            print(f"Failed while initializing logger: {e}")
            pass

    def reset(self):
        """
        Clears and reinitializes log_file.txt with a fresh header banner.
        """
        self.create_log_file()

    def add(self, type_, message, remarks=""):
        """
        This function will append the log messages into log file.

        There are 9 types of logs:
        1) Begin --> BEG
        2) End   --> END
        3) Check --> CHK
        4) Pass  --> PAS
        5) Error --> ERR
        6) Line no > LIN
        7) Type  --> TYP
        8) Message --> MSG
        9) Name  --> NAM --> for title and for developers
        """
        try:
            log_filepath = os.path.join(path, filename.lstrip('/'))
            self.message = str(message)
            self.type = str(type_).upper()
            rem = str(remarks).replace("\n", " ").strip() if remarks else "-"
            self.remarks = rem

            # Reset log file when starting a new batch run (BEG) or if file does not exist
            if not os.path.exists(log_filepath) or (self.type == "BEG" and not getattr(self, "resuming", False)):
                self.create_log_file()

            if rem != "-":
                print(f"{self.type} {self.message} | AI Remarks: {rem}")
            else:
                print(f"{self.type} {self.message}")

            with open(log_filepath, "a", encoding="utf-8") as file:
                date = datetime.now().strftime("%d-%m-%Y")
                time = datetime.now().strftime("%H:%M:%S.%f")
                if self.type == "BEG":
                    file.write("--"*75 + "\n")
                    file.write(f"->  {date} {time}   | {self.type:<4} | {self.message:<79} | {self.remarks}\n")
                    file.write("--"*75 + "\n")
                elif self.type == "END":
                    file.write(f"->  {date} {time}   | {self.type:<4} | {self.message:<79} | {self.remarks}\n")
                    file.write("--"*75 + "\n")
                elif self.type == "NAM":
                    file.write("\n")
                    file.write(" "*45 + self.message + "\n")
                else:
                    file.write(f"->  {date} {time}   | {self.type:<4} | {self.message:<79} | {self.remarks}\n")
        except Exception as e:
            print("Failed to add logs to log file: ", e)



logs = Logger()
